from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from io import BytesIO
from threading import BoundedSemaphore
from time import monotonic
from typing import Annotated, BinaryIO
from urllib.parse import urlencode

import httpx
from anyio import fail_after, to_thread
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.types import Message

from makersfridge.catalog_bundle import MAX_CATALOG_BUNDLE_BYTES, read_catalog_bundle
from makersfridge.http import DestinationDeniedError, PublicNetworkTransport
from makersfridge_web.config import Settings
from makersfridge_web.custom_catalogs import (
    CatalogSummary,
    CustomCatalogError,
    list_catalogs,
    save_bundle,
)
from makersfridge_web.model_routes import User, text_field

ZIP_TOO_LARGE = "Catalog ZIP files can be up to 64 MiB."
MAX_UPLOAD_BYTES = MAX_CATALOG_BUNDLE_BYTES + 64 * 1024
MAX_LINK_LENGTH = 2048
MAX_LINK_FORM_BYTES = 32 * 1024
UPLOAD_DEADLINE_SECONDS = 120
FETCH_DEADLINE_SECONDS = 30


class CatalogMultipartParser(MultiPartParser):
    # Keep one bounded upload in memory instead of filling the container's 64 MiB /tmp.
    spool_max_size = MAX_UPLOAD_BYTES


def bounded_import_request(
    request: Request, media_type: str, limit: int, too_large: str,
) -> Request:
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != media_type:
        raise HTTPException(415, "Use the catalog import form to submit your ZIP or URL.")
    declared_size = request.headers.get("content-length")
    if declared_size is not None:
        if not re.fullmatch(r"[0-9]{1,16}", declared_size):
            raise HTTPException(400, "Invalid content length.")
        if int(declared_size) > limit:
            raise HTTPException(413, too_large)
    received = 0

    async def receive() -> Message:
        nonlocal received
        message = await request.receive()
        if message["type"] == "http.request":
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(413, too_large)
        return message

    return Request(request.scope, receive)


def download_catalog_bundle(
    raw_url: str, *, transport: httpx.BaseTransport | None = None,
) -> BytesIO:
    raw_url = raw_url.strip()
    invalid_url = "Enter a direct HTTPS URL for a public catalog ZIP."
    try:
        url = httpx.URL(raw_url)
    except httpx.InvalidURL as error:
        raise HTTPException(422, invalid_url) from error
    if (
        len(raw_url) > MAX_LINK_LENGTH or url.scheme != "https" or not url.host
        or url.userinfo or url.port is not None or url.fragment
    ):
        raise HTTPException(422, invalid_url)

    deadline = monotonic() + FETCH_DEADLINE_SECONDS
    archive = BytesIO()
    try:
        with (
            httpx.Client(
                follow_redirects=False, trust_env=False,
                timeout=httpx.Timeout(5.0), transport=transport or PublicNetworkTransport(),
                headers={"Accept": "application/zip, application/octet-stream",
                         "Accept-Encoding": "identity"},
            ) as client,
            client.stream("GET", url) as response,
        ):
            if response.is_redirect:
                raise HTTPException(422, "Use the final catalog ZIP URL without redirects.")
            if response.status_code != 200:
                raise HTTPException(502, "The catalog URL did not return a ZIP download.")
            if response.headers.get("content-encoding", "").lower() not in ("", "identity"):
                raise HTTPException(502, "The catalog URL must return raw ZIP bytes.")
            size = response.headers.get("content-length")
            if size is not None:
                if not re.fullmatch(r"[0-9]{1,16}", size):
                    raise HTTPException(502, "The catalog URL returned an invalid size.")
                if int(size) > MAX_CATALOG_BUNDLE_BYTES:
                    raise HTTPException(413, ZIP_TOO_LARGE)
            for chunk in response.iter_raw():
                if monotonic() >= deadline:
                    raise HTTPException(504, "The catalog download timed out. Try again.")
                if archive.tell() + len(chunk) > MAX_CATALOG_BUNDLE_BYTES:
                    raise HTTPException(413, ZIP_TOO_LARGE)
                archive.write(chunk)
    except DestinationDeniedError as error:
        raise HTTPException(422, "The catalog URL must resolve to a public address.") from error
    except httpx.TimeoutException as error:
        raise HTTPException(504, "The catalog download timed out. Try again.") from error
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise HTTPException(502, "The catalog ZIP could not be downloaded.") from error
    archive.seek(0)
    return archive


def custom_catalog_router(
    settings: Settings,
    templates: Jinja2Templates,
    require_user: Callable[[Request], Awaitable[User]],
    check_csrf: Callable[[Request, str, User], None],
) -> APIRouter:
    router = APIRouter()
    upload_slot = BoundedSemaphore()
    download_slot = BoundedSemaphore()

    def catalog_page(
        request: Request, user: User, imported: str = "", *,
        error: str = "", status_code: int = 200,
    ) -> Response:
        catalogs = list_catalogs(settings.state_db, str(user["id"]))
        imported_name = next((entry["name"] for entry in catalogs if entry["id"] == imported), "")
        return templates.TemplateResponse(
            request, "custom_catalogs.html", {
                "user": user, "local_mode": settings.local_mode,
                "catalogs": catalogs, "imported_name": imported_name, "error": error,
            }, status_code=status_code,
        )

    @router.get("/custom-catalogs", response_class=HTMLResponse)
    def custom_catalog_index(
        request: Request, imported: Annotated[str, Query(max_length=128)] = "",
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        return catalog_page(request, user, imported)

    def save_import(stream: BinaryIO, owner: str) -> CatalogSummary:
        try:
            bundle = read_catalog_bundle(stream)
            return save_bundle(settings.catalog_db, settings.state_db, owner, bundle)
        except CustomCatalogError as error:
            raise HTTPException(error.status_code, str(error)) from error
        except ValueError as error:
            detail = str(error)[:300] or "Choose a valid Maker's Fridge catalog ZIP."
            raise HTTPException(422, detail) from error

    async def upload_catalog(request: Request, user: User) -> CatalogSummary:
        upload = bounded_import_request(request, "multipart/form-data", MAX_UPLOAD_BYTES,
                                        ZIP_TOO_LARGE)
        try:
            with fail_after(UPLOAD_DEADLINE_SECONDS):
                async with aclosing(upload.stream()) as stream:
                    parser = CatalogMultipartParser(
                        upload.headers, stream, max_files=1, max_fields=1, max_part_size=1024,
                    )
                    form = await parser.parse()
        except TimeoutError as error:
            raise HTTPException(408, "The catalog upload timed out. Try again.") from error
        except MultiPartException as error:
            raise HTTPException(400, "Choose one catalog ZIP file.") from error
        try:
            check_csrf(request, text_field(form, "csrf"), user)
            file = form.get("file")
            if not isinstance(file, UploadFile) or not file.filename:
                raise HTTPException(422, "Choose a catalog ZIP file.")
            if file.size is not None and file.size > MAX_CATALOG_BUNDLE_BYTES:
                raise HTTPException(413, ZIP_TOO_LARGE)
            return await run_in_threadpool(save_import, file.file, str(user["id"]))
        finally:
            await form.close()

    def download_with_slot(url: str) -> BytesIO:
        # A resolver can outlive the request timeout. Keep at most one such worker in flight.
        if not download_slot.acquire(blocking=False):
            raise HTTPException(503, "A catalog download is already running. Try again shortly.")
        try:
            return download_catalog_bundle(url)
        finally:
            download_slot.release()

    async def download_catalog(request: Request, user: User) -> CatalogSummary:
        submitted = bounded_import_request(
            request, "application/x-www-form-urlencoded", MAX_LINK_FORM_BYTES,
            "The catalog URL is too long.",
        )
        try:
            with fail_after(UPLOAD_DEADLINE_SECONDS):
                async with submitted.form(max_files=0, max_fields=2,
                                          max_part_size=MAX_LINK_FORM_BYTES) as form:
                    check_csrf(request, text_field(form, "csrf"), user)
                    url = text_field(form, "url")
            with fail_after(FETCH_DEADLINE_SECONDS):
                archive = await to_thread.run_sync(download_with_slot, url, abandon_on_cancel=True)
        except TimeoutError as error:
            raise HTTPException(504, "The catalog download timed out. Try again.") from error
        with archive:
            return await run_in_threadpool(save_import, archive, str(user["id"]))

    async def import_catalog(
        request: Request, user: User,
        operation: Callable[[Request, User], Awaitable[CatalogSummary]],
    ) -> Response:
        try:
            if not upload_slot.acquire(blocking=False):
                raise HTTPException(503, "A catalog import is already running. Try again shortly.")
            try:
                summary = await operation(request, user)
            finally:
                upload_slot.release()
        except HTTPException as error:
            if error.status_code == 403:
                raise
            return await run_in_threadpool(
                catalog_page, request, user, error=str(error.detail), status_code=error.status_code,
            )
        return RedirectResponse(
            f"/custom-catalogs?{urlencode({'imported': summary['id']})}", status_code=303,
        )

    @router.post("/custom-catalogs/upload", response_class=HTMLResponse)
    async def custom_catalog_upload(
        request: Request, user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        return await import_catalog(request, user, upload_catalog)

    @router.post("/custom-catalogs/url", response_class=HTMLResponse)
    async def custom_catalog_url(
        request: Request, user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        return await import_catalog(request, user, download_catalog)

    return router
