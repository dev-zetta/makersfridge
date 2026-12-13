from __future__ import annotations

import logging
import re
import sqlite3
from asyncio import Lock
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from makersfridge.vendor_packs import NumberedVendor, Vendor
from makersfridge_web.catalog import suppliers
from makersfridge_web.config import Settings
from makersfridge_web.model_routes import User
from makersfridge_web.vendor_catalogs import (
    VendorCatalogError,
    cached_registry,
    complete_setup,
    hidden_vendors,
    install_vendor,
    installed_vendors,
    refresh_registry,
    set_vendor_hidden,
    setup_complete,
)

LOGGER = logging.getLogger(__name__)
VENDOR_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,127}")


@dataclass(frozen=True)
class InstallJob:
    state: Literal["queued", "downloading", "failed"]
    offline: bool
    error: str = ""


def vendor_catalog_router(
    settings: Settings,
    templates: Jinja2Templates,
    require_user: Callable[[Request], Awaitable[User]],
    check_csrf: Callable[[Request, str, User], None],
) -> APIRouter:
    router = APIRouter()
    if not settings.local_mode:
        return router

    state_path = settings.state_db
    installs = Lock()
    mutations = Lock()
    jobs: dict[str, InstallJob] = {}
    checking = False
    registry_error = ""

    def installed_catalogs() -> list[dict[str, object]]:
        catalogs: list[dict[str, object]] = [
            asdict(vendor) for vendor in installed_vendors(state_path)
        ]
        if not settings.desktop_reference_only:
            installed_ids = {vendor["id"] for vendor in catalogs}
            hidden = set(hidden_vendors(state_path))
            catalogs.extend(
                {
                    "id": vendor["id"], "name": vendor["label"],
                    "product_count": vendor["count"], "hidden": vendor["id"] in hidden,
                    "version": None, "offline": True,
                }
                for vendor in suppliers(settings.catalog_db) if vendor["id"] not in installed_ids
            )
        return catalogs

    @router.get("/settings/catalogs", response_class=HTMLResponse)
    def settings_page(
        request: Request,
        setup: bool = False,
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        return templates.TemplateResponse(
            request, "vendor_catalogs.html", {
                "user": user, "local_mode": True,
                "setup": setup and not setup_complete(state_path),
            },
        )

    @router.get("/settings/catalogs/status")
    async def status(
        user: User = Depends(require_user),  # noqa: B008
    ) -> JSONResponse:
        def catalogs() -> tuple[list[dict[str, object]], list[dict[str, object]]]:
            try:
                registry = cached_registry(state_path)
            except VendorCatalogError:
                registry = None
            available: list[dict[str, object]] = []
            numbered: dict[str, NumberedVendor] = {}
            if registry is not None:
                for vendor in registry.vendors:
                    release = vendor if isinstance(vendor, NumberedVendor) else None
                    if release is not None:
                        numbered[vendor.id] = release
                    available.append({
                        "id": vendor.id, "name": vendor.name,
                        "version": release.version if release is not None else None,
                        "content_id": release.content_id if release is not None else vendor.version,
                        "product_count": vendor.product_count,
                        "metadata_size": vendor.metadata.size,
                        "offline_size": sum(asset.size for asset in vendor.assets),
                        "changelog": [
                            {"version": change.version, "summary": change.summary}
                            for change in release.changelog
                        ] if release is not None else [],
                    })
            installed = installed_catalogs()
            for catalog in installed:
                content_id = catalog["version"]
                release = numbered.get(str(catalog["id"]))
                catalog["content_id"] = content_id
                catalog["version"] = next((
                    change.version for change in release.changelog
                    if change.content_id == content_id
                ), None) if release is not None else None
            return available, installed

        # A concurrent download that finishes while reading the database needs one more poll.
        current_jobs = jobs.copy()
        current_check = checking
        available, installed = await run_in_threadpool(catalogs)
        return JSONResponse({
            "available": available, "installed": installed,
            "checking": current_check, "registry_error": registry_error,
            "jobs": {vendor_id: asdict(job) for vendor_id, job in current_jobs.items()},
        })

    async def check_for_updates() -> None:
        nonlocal checking, registry_error
        try:
            await run_in_threadpool(refresh_registry, state_path)
        except VendorCatalogError as error:
            registry_error = str(error)
        except (OSError, sqlite3.Error):
            LOGGER.exception("Could not save the vendor registry")
            registry_error = "The vendor list could not be saved."
        finally:
            checking = False

    @router.post("/settings/catalogs/refresh", status_code=202)
    async def queue_refresh(
        request: Request,
        background: BackgroundTasks,
        csrf: Annotated[str, Form(max_length=128)],
        user: User = Depends(require_user),  # noqa: B008
    ) -> dict[str, bool]:
        nonlocal checking, registry_error
        check_csrf(request, csrf, user)
        if not checking:
            checking = True
            registry_error = ""
            background.add_task(check_for_updates)
        return {"checking": True}

    async def install(vendor: Vendor, offline: bool) -> None:
        async with installs:
            jobs[vendor.id] = InstallJob("downloading", offline)
            try:
                await run_in_threadpool(
                    install_vendor, state_path, vendor, offline=offline,
                    base_path=settings.catalog_db,
                )
            except VendorCatalogError as error:
                jobs[vendor.id] = InstallJob("failed", offline, str(error))
            except (OSError, sqlite3.Error):
                LOGGER.exception("Could not install vendor catalog %s", vendor.id)
                jobs[vendor.id] = InstallJob("failed", offline, "The catalog could not be saved.")
            else:
                jobs.pop(vendor.id, None)

    @router.post("/settings/catalogs/install", status_code=202)
    async def queue_install(
        request: Request,
        background: BackgroundTasks,
        csrf: Annotated[str, Form(max_length=128)],
        vendor_ids: Annotated[list[str], Form(min_length=1, max_length=512)],
        offline: Annotated[bool, Form()] = False,
        user: User = Depends(require_user),  # noqa: B008
    ) -> dict[str, list[str]]:
        check_csrf(request, csrf, user)
        if any(VENDOR_ID.fullmatch(vendor_id) is None for vendor_id in vendor_ids):
            raise HTTPException(422, "Choose vendors from the catalog list.")
        async with mutations:
            try:
                registry = await run_in_threadpool(cached_registry, state_path)
            except VendorCatalogError as error:
                raise HTTPException(422, "Check for updates to reload the vendor list.") from error
            available = {vendor.id: vendor for vendor in registry.vendors} if registry else {}
            selected = {
                vendor_id: available[vendor_id]
                for vendor_id in vendor_ids if vendor_id in available
            }
            if set(vendor_ids) != selected.keys():
                raise HTTPException(422, "A selected vendor is no longer available.")
            if offline and any(not vendor.assets for vendor in selected.values()):
                raise HTTPException(422, "A selected vendor has no offline files.")
            await run_in_threadpool(complete_setup, state_path)
            for vendor in selected.values():
                job = jobs.get(vendor.id)
                if job is not None and job.state != "failed":
                    continue
                jobs[vendor.id] = InstallJob("queued", offline)
                pack = vendor.legacy() if isinstance(vendor, NumberedVendor) else vendor
                background.add_task(install, pack, offline)
        return {"queued": list(selected)}

    @router.post("/settings/catalogs/visibility")
    async def change_visibility(
        request: Request,
        csrf: Annotated[str, Form(max_length=128)],
        vendor_id: Annotated[str, Form(max_length=128)],
        hidden: Annotated[bool, Form()],
        user: User = Depends(require_user),  # noqa: B008
    ) -> dict[str, bool]:
        check_csrf(request, csrf, user)
        if VENDOR_ID.fullmatch(vendor_id) is None:
            raise HTTPException(422, "Choose a vendor from the catalog list.")
        if not any(
            vendor["id"] == vendor_id for vendor in await run_in_threadpool(installed_catalogs)
        ):
            raise HTTPException(422, "Install this catalog before changing its visibility.")
        try:
            await run_in_threadpool(set_vendor_hidden, state_path, vendor_id, hidden)
        except VendorCatalogError as error:
            raise HTTPException(422, str(error)) from error
        return {"hidden": hidden}

    @router.post("/settings/catalogs/skip")
    def skip_setup(
        request: Request,
        csrf: Annotated[str, Form(max_length=128)],
        user: User = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        complete_setup(state_path)
        return RedirectResponse("/", status_code=303)

    return router
