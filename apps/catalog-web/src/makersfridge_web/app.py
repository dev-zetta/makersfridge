from __future__ import annotations

import errno
import re
import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from tempfile import SpooledTemporaryFile
from threading import BoundedSemaphore
from typing import Annotated, Any, cast
from urllib.parse import quote, urlencode
from uuid import uuid4

from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request, status
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from makersfridge.lfs import is_lfs_pointer
from makersfridge_web.builds import BUILD_STATUSES
from makersfridge_web.catalog import (
    SearchFilters,
    asset_record,
    catalog_version,
    categories,
    decimal_filter,
    existing_product_ids,
    product_detail,
    search_products,
    suppliers,
)
from makersfridge_web.config import Settings
from makersfridge_web.custom_catalog_routes import custom_catalog_router
from makersfridge_web.custom_catalogs import (
    ASSET_MARKER,
    PRODUCT_ID_PREFIX,
    VENDOR_ASSET_MARKER,
    CustomCatalogError,
    catalog_for,
    read_asset,
)
from makersfridge_web.model_routes import SKILL_IMPORT_PATH, model_router
from makersfridge_web.parts import (
    accessible_lists,
    current_price,
    export_list,
    list_access,
    list_view,
)
from makersfridge_web.project_export import ProjectExportError, build_project_archive
from makersfridge_web.project_routes import (
    list_mutation_destination,
    owned_list_project_id,
    project_router,
)
from makersfridge_web.security import (
    LEGACY_SESSION_COOKIE,
    PASSWORDS,
    REMEMBERED_SESSION_LIFETIME,
    SESSION_COOKIE,
    SESSION_LIFETIME,
    now,
    token,
    token_hash,
    verify_password,
)
from makersfridge_web.state import connect, migrate
from makersfridge_web.vendor_catalog_routes import vendor_catalog_router
from makersfridge_web.vendor_catalogs import (
    hidden_vendors,
    installed_vendors,
    is_vendor_product,
    setup_complete,
    vendor_product_ids,
)
from makersfridge_web.vendor_photos import vendor_photo

PACKAGE = Path(__file__).parent
REGION_COOKIE = "makersfridge_region"
LEGACY_REGION_COOKIE = "makers_supply_region"
REGION_OPTIONS = (
    ("global", "All / Global"),
    ("us", "USA"),
    ("eu", "EU"),
    ("uk", "UK"),
    ("ca", "Canada"),
    ("au", "Australia"),
    ("jp", "Japan"),
    ("kr", "Korea"),
    ("asia", "Asia"),
)
REGION_LABELS = dict(REGION_OPTIONS)
LOCAL_USER_ID = "local-user"
LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_ATTEMPT_LIMIT = 5
LOGIN_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
PRIVATE_NO_STORE = {"Cache-Control": "private, no-store"}
INVITE_HEADERS = {**PRIVATE_NO_STORE, "Referrer-Policy": "no-referrer"}


class LimitedFileResponse(StreamingResponse):
    def __init__(
        self, stream: SpooledTemporaryFile[bytes] | BytesIO, slot: BoundedSemaphore,
        headers: dict[str, str], *, media_type: str, status_code: int = 200,
        length: int | None = None,
    ) -> None:
        self.stream = stream
        self.slot = slot
        self.length = length
        super().__init__(
            self.content(), media_type=media_type, status_code=status_code, headers=headers,
        )

    async def content(self) -> AsyncIterator[bytes]:
        remaining = self.length
        while remaining is None or remaining > 0:
            limit = 64 * 1024 if remaining is None else min(remaining, 64 * 1024)
            chunk = await run_in_threadpool(self.stream.read, limit)
            if not chunk:
                break
            yield chunk
            if remaining is not None:
                remaining -= len(chunk)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                self.stream.close()
            finally:
                self.slot.release()


def selected_region(request: Request, explicit: str | None = None) -> str:
    candidate = explicit or request.cookies.get(
        REGION_COOKIE, request.cookies.get(LEGACY_REGION_COOKIE, "us")
    )
    return candidate if candidate in REGION_LABELS else "us"


def region_template_context(request: Request) -> dict[str, object]:
    region = selected_region(request, request.query_params.get("region"))
    return_query = [
        (key, value)
        for key, value in request.query_params.multi_items()
        if key not in {"region", "page"}
    ]
    return_url = request.url.path
    if return_query:
        return_url = f"{return_url}?{urlencode(return_query)}"
    return {
        "global_region": region,
        "global_region_label": REGION_LABELS[region],
        "global_region_options": REGION_OPTIONS,
        "global_region_return_url": return_url,
    }


templates = Jinja2Templates(
    directory=PACKAGE / "templates", context_processors=[region_template_context]
)


def human_datetime(value: object) -> str:
    """Return an ISO timestamp as a readable UTC fallback for server-rendered pages."""
    if value in (None, ""):
        return "Not published"
    raw = str(value)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    parsed = parsed.astimezone(UTC)
    clock = parsed.strftime("%I:%M %p").lstrip("0")
    return f"{parsed.strftime('%b')} {parsed.day}, {parsed.year} at {clock} UTC"


templates.env.filters["human_datetime"] = human_datetime


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()
    project_export_slot = BoundedSemaphore()
    custom_asset_slots = BoundedSemaphore(4)
    login_cookie = "__Host-makersfridge-login" if settings.secure_cookies else "makersfridge_login"

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        migrate(settings.state_db)
        if settings.local_mode:
            with connect(settings.state_db) as connection, connection:
                connection.execute(
                    """INSERT OR IGNORE INTO users
                       VALUES (?, 'Local user', 'login-disabled', 1, 1, ?)""",
                    (LOCAL_USER_ID, now().isoformat()),
                )
        yield

    app = FastAPI(title="Maker's Fridge", lifespan=lifespan)
    app.state.settings = settings
    app.mount("/static", StaticFiles(directory=PACKAGE / "static"), name="static")

    desktop_access = settings.desktop_access
    if desktop_access is not None:
        desktop_auth = f"Bearer {desktop_access.token}".encode("ascii")

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        if desktop_access is not None:
            if request.headers.getlist("host") != [desktop_access.host]:
                return Response(status_code=400)
            # The skill supplies a one-use credential scoped to this route.
            skill_import = (
                request.method == "POST" and request.scope["path"] == SKILL_IMPORT_PATH
            )
            if not skill_import:
                authorization = request.headers.getlist("authorization")
                if len(authorization) != 1 or not secrets.compare_digest(
                    authorization[0].encode("latin-1"), desktop_auth
                ):
                    return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
                if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.getlist(
                    "origin"
                ) != [desktop_access.origin]:
                    return Response(status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; connect-src 'self'; object-src 'none'; "
            "base-uri 'self'; frame-ancestors 'none'"
        )
        response.headers["Referrer-Policy"] = "same-origin"
        request_path = request.scope["path"]
        content_type = response.headers.get("content-type", "").partition(";")[0]
        if content_type in {"text/html", "application/json"} and request_path != "/healthz":
            response.headers.update(PRIVATE_NO_STORE)
        if request_path.startswith("/invite/"):
            response.headers.update(INVITE_HEADERS)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if settings.secure_cookies:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    async def current_user(request: Request) -> sqlite3.Row | dict[str, object] | None:
        if settings.local_mode:
            return {
                "id": LOCAL_USER_ID,
                "username": "Local user",
                "is_admin": 1,
                "active": 1,
                "csrf_token": token_hash("local-csrf", settings.secret_key),
            }
        raw = request.cookies.get(SESSION_COOKIE) or request.cookies.get(LEGACY_SESSION_COOKIE)
        if not raw:
            return None
        with connect(settings.state_db) as connection:
            return cast(
                sqlite3.Row | None,
                connection.execute(
                    """SELECT users.*, sessions.csrf_token
                   FROM sessions JOIN users ON users.id = sessions.user_id
                   WHERE sessions.token_hash = ? AND sessions.expires_at > ?
                   AND users.active = 1""",
                    (token_hash(raw, settings.secret_key), now().isoformat()),
                ).fetchone(),
            )

    async def require_user(request: Request) -> sqlite3.Row | dict[str, object]:
        user = await current_user(request)
        if user is None:
            raise HTTPException(status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})
        return user

    def check_csrf(
        request: Request, supplied: str, user: sqlite3.Row | dict[str, object]
    ) -> None:
        if not secrets.compare_digest(str(user["csrf_token"]), supplied):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid CSRF token")

    app.include_router(model_router(settings, templates, require_user, check_csrf))
    app.include_router(custom_catalog_router(settings, templates, require_user, check_csrf))
    if settings.local_mode:
        app.include_router(vendor_catalog_router(settings, templates, require_user, check_csrf))

    reference_vendors = (
        {str(entry["id"]) for entry in suppliers(settings.catalog_db)}
        if settings.desktop_reference_only else set()
    )

    def excluded_suppliers() -> tuple[str, ...]:
        if not settings.local_mode:
            return ()
        hidden = set(hidden_vendors(settings.state_db))
        if reference_vendors:
            installed = {vendor.id for vendor in installed_vendors(settings.state_db)}
            hidden.update(reference_vendors - installed)
        return tuple(sorted(hidden))

    async def user_catalog(user_id: str) -> Path:
        try:
            return await run_in_threadpool(
                catalog_for, settings.catalog_db, settings.state_db, user_id,
                include_vendors=settings.local_mode,
            )
        except (CustomCatalogError, OSError, sqlite3.Error) as error:
            raise HTTPException(503, "Catalog is unavailable") from error

    app.include_router(project_router(settings, templates, require_user, check_csrf, user_catalog))

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        try:
            version = catalog_version(settings.catalog_db)
        except (FileNotFoundError, sqlite3.Error):
            raise HTTPException(503, "Catalog database is unavailable") from None
        return {"status": "ok", "catalog_schema": str(version)}

    @app.get("/region")
    async def set_region(
        region: str,
        return_to: Annotated[str, Query(alias="next")] = "/",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        del user
        if region not in REGION_LABELS:
            raise HTTPException(422, "Invalid region")
        if not return_to.startswith("/") or return_to.startswith("//"):
            return_to = "/"
        response = RedirectResponse(return_to, status_code=303)
        response.set_cookie(
            REGION_COOKIE,
            region,
            httponly=True,
            secure=settings.secure_cookies,
            samesite="lax",
            max_age=365 * 24 * 60 * 60,
        )
        return response

    def browse_context(
        catalog_db: Path,
        query: str,
        category: str,
        supplier_id: str,
        region: str,
        availability: str,
        asset_kind: str,
        lifecycle: str,
        minimum_price: str,
        maximum_price: str,
        view: str,
        page: int,
    ) -> tuple[list[dict[str, Any]], int, SearchFilters]:
        filters = SearchFilters(
            query=query,
            category=category,
            supplier_id=supplier_id,
            region=region,
            availability=availability,
            asset_kind=asset_kind,
            lifecycle=lifecycle,
            minimum_price=decimal_filter(minimum_price),
            maximum_price=decimal_filter(maximum_price),
            view=view if view in {"grid", "list", "compact"} else "grid",
            page=page,
            hidden_suppliers=excluded_suppliers(),
            source_photo_products=(
                vendor_product_ids(settings.state_db) if settings.local_mode else frozenset()
            ),
        )
        products, total = search_products(catalog_db, filters)
        return products, total, replace(filters, page=filters.bounded_page(total))

    @app.get("/", response_class=HTMLResponse)
    async def browse(
        request: Request,
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
        q: str = "",
        category: str = "",
        supplier_id: str = "",
        region: str | None = None,
        availability: str = "",
        asset_kind: str = "",
        lifecycle: str = "active",
        min_price: str = "",
        max_price: str = "",
        view: str = "grid",
        page: int = 1,
        list_id: str = "",
    ) -> Any:
        if settings.desktop_reference_only and not setup_complete(settings.state_db):
            return RedirectResponse("/settings/catalogs?setup=1", status_code=303)
        region = selected_region(request, region)
        catalog_db = await user_catalog(str(user["id"]))
        try:
            products, total, filters = browse_context(
                catalog_db, q, category, supplier_id, region, availability, asset_kind, lifecycle,
                min_price, max_price, view, page
            )
            category_items = categories(catalog_db, region, supplier_id, filters.hidden_suppliers)
            supplier_items = suppliers(catalog_db, filters.hidden_suppliers)
        except (FileNotFoundError, sqlite3.Error) as error:
            raise HTTPException(503, str(error)) from error
        editable_lists = [
            item
            for item in accessible_lists(
                settings.state_db, str(user["id"]), is_admin=bool(user["is_admin"])
            )
            if item["role"] != "viewer"
        ]
        target_list_id = list_id if any(
            item["id"] == list_id for item in editable_lists
        ) else ""
        query_values = {
            "q": filters.query,
            "category": filters.category,
            "supplier_id": filters.supplier_id,
            "region": filters.region,
            "availability": filters.availability,
            "asset_kind": filters.asset_kind,
            "lifecycle": filters.lifecycle,
            "min_price": str(filters.minimum_price or ""),
            "max_price": str(filters.maximum_price or ""),
            "view": filters.view,
            "list_id": target_list_id,
        }

        def page_url(target: int) -> str:
            return f"?{urlencode({**query_values, 'page': target})}"

        return templates.TemplateResponse(
            request,
            "catalog.html",
            {
                "user": user,
                "products": products,
                "total": total,
                "filters": filters,
                "categories": category_items,
                "suppliers": supplier_items,
                "editable_lists": editable_lists,
                "local_mode": settings.local_mode,
                "private_product_prefix": PRODUCT_ID_PREFIX,
                "target_list_id": target_list_id,
                "catalog_return_url": f"/?{urlencode({**query_values, 'page': filters.page})}",
                "previous_url": page_url(filters.page - 1) if filters.page > 1 else None,
                "next_url": (
                    page_url(filters.page + 1)
                    if filters.page * filters.page_size < total
                    else None
                ),
                "view_urls": {
                    mode: f"?{urlencode({**query_values, 'view': mode, 'page': 1})}"
                    for mode in ("grid", "list", "compact")
                },
            },
        )

    @app.get("/api/products")
    async def products_api(
        request: Request,
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
        q: str = "",
        category: str = "",
        supplier_id: str = "",
        region: str | None = None,
        availability: str = "",
        asset_kind: str = "",
        lifecycle: str = "active",
        min_price: str = "",
        max_price: str = "",
        view: str = "grid",
        page: int = 1,
    ) -> JSONResponse:
        region = selected_region(request, region)
        products, total, filters = browse_context(
            await user_catalog(str(user["id"])), q, category, supplier_id, region,
            availability, asset_kind, lifecycle,
            min_price, max_price, view, page
        )
        return JSONResponse({"items": products, "total": total, "page": filters.page})

    @app.get("/products/{product_id}", response_class=HTMLResponse)
    async def product_page(
        request: Request,
        product_id: str,
        region: str | None = None,
        return_to: str = "",
        list_id: str = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> Any:
        region = selected_region(request, region)
        product = product_detail(
            await user_catalog(str(user["id"])), product_id, region,
            source_photos=settings.local_mode and is_vendor_product(settings.state_db, product_id),
        )
        if product is None:
            raise HTTPException(404, "Product not found")
        editable_lists = [
            item for item in accessible_lists(
                settings.state_db, str(user["id"]), is_admin=bool(user["is_admin"])
            ) if item["role"] != "viewer"
        ]
        return templates.TemplateResponse(
            request, "product.html",
            {
                "user": user,
                "product": product,
                "editable_lists": editable_lists,
                "target_list_id": list_id if any(
                    item["id"] == list_id for item in editable_lists
                ) else "",
                "local_mode": settings.local_mode,
                "catalog_return_url": (
                    return_to if return_to == "/" or return_to.startswith("/?")
                    else f"/?region={region}"
                ),
            },
        )

    if settings.local_mode:
        @app.get("/vendor-photos/{product_id}/{asset_id}")
        async def vendor_photo_file(
            product_id: str,
            asset_id: str,
            user: sqlite3.Row = Depends(require_user),  # noqa: B008
        ) -> FileResponse:
            if not await run_in_threadpool(is_vendor_product, settings.state_db, product_id):
                raise HTTPException(404, "Product photo is unavailable")
            catalog_db = await user_catalog(str(user["id"]))
            asset = asset_record(catalog_db, product_id, asset_id)
            if (
                not asset or asset["kind"] != "image" or asset["rejection_reason"]
                or asset["parent_asset_id"] or asset["blob_path"]
            ):
                raise HTTPException(404, "Product photo is unavailable")
            source = await run_in_threadpool(
                vendor_photo, settings.state_db.parent, str(asset["source_url"]),
            )
            if source is None:
                raise HTTPException(404, "Product photo is unavailable")
            return FileResponse(
                source,
                media_type="image/webp",
                headers={"Cache-Control": "private, max-age=86400"},
            )

    @app.get("/assets/{product_id}/{asset_id}")
    async def asset_file(
        request: Request,
        product_id: str,
        asset_id: str,
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
        download: Annotated[bool, Query()] = False,
    ) -> StreamingResponse:
        user_id = str(user["id"])
        asset = asset_record(await user_catalog(user_id), product_id, asset_id)
        if asset is None or not asset["blob_path"] or asset["rejection_reason"]:
            raise HTTPException(404, "Asset is unavailable")
        blob_path = str(asset["blob_path"])
        custom = product_id.startswith(PRODUCT_ID_PREFIX) and blob_path.startswith(ASSET_MARKER)
        if custom:
            path = None
            size = int(asset["size"])
            suffix = Path(str(asset["original_filename"])).suffix.casefold()
        else:
            root = (
                settings.state_db.parent
                if settings.local_mode and blob_path.startswith(VENDOR_ASSET_MARKER)
                else settings.root
            ).resolve()
            path = (root / blob_path).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise HTTPException(404, "Asset blob is unavailable")
            if is_lfs_pointer(path):
                raise HTTPException(404, "Asset blob needs to be downloaded with Git LFS")
            size = path.stat().st_size
            suffix = path.suffix.casefold()
        inline = asset["kind"] == "image" or (
            asset["kind"] == "model" and suffix in {".stl", ".3mf"}
        )
        start, end, status_code = 0, max(size - 1, 0), 200
        requested_range = request.headers.get("range", "")
        if requested_range.startswith("bytes=") and "," not in requested_range:
            first, _, last = requested_range.removeprefix("bytes=").partition("-")
            try:
                if first:
                    start = int(first)
                    end = min(int(last), size - 1) if last else size - 1
                elif last:
                    start = max(size - int(last), 0)
                if start < 0 or start > end or start >= size:
                    raise ValueError
                status_code = 206
            except ValueError as error:
                raise HTTPException(416, "Requested range is not satisfiable") from error

        length = end - start + 1
        filename = quote(str(asset["original_filename"]), safe="")
        disposition = (
            "inline" if inline and not download else f"attachment; filename*=UTF-8''{filename}"
        )
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Content-Disposition": disposition,
        }
        if status_code == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"

        if path is None:
            if not custom_asset_slots.acquire(blocking=False):
                raise HTTPException(503, "Catalog downloads are busy. Try again shortly.")
            try:
                data = await run_in_threadpool(
                    read_asset, settings.state_db, user_id, product_id, asset_id,
                    expected_sha256=asset["sha256"],
                )
                if data is None or len(data) != size:
                    raise HTTPException(404, "Asset blob is unavailable")
                stream = BytesIO(data)
                stream.seek(start)
                return LimitedFileResponse(
                    stream, custom_asset_slots, {**headers, **PRIVATE_NO_STORE},
                    media_type=str(asset["media_type"]), status_code=status_code, length=length,
                )
            except BaseException:
                custom_asset_slots.release()
                raise

        async def content() -> AsyncIterator[bytes]:
            remaining = length
            with path.open("rb") as stream:
                stream.seek(start)
                while remaining:
                    chunk = stream.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return StreamingResponse(
            content(),
            status_code=status_code,
            media_type=str(asset["media_type"]),
            headers=headers,
        )

    def permission(list_id: str, user: sqlite3.Row, *, owner: bool = False) -> dict[str, Any]:
        selected = list_access(
            settings.state_db, list_id, str(user["id"]), is_admin=bool(user["is_admin"])
        )
        if selected is None:
            raise HTTPException(404, "Parts list not found")
        allowed = {"owner", "admin"} if owner else {"owner", "admin", "editor"}
        if selected["role"] not in allowed:
            raise HTTPException(403, "This list is read-only")
        return selected

    def require_private_list(connection: sqlite3.Connection, list_id: str, user_id: str) -> None:
        private_list = connection.execute(
            """SELECT 1 FROM lists WHERE id=? AND owner_id=?
               AND NOT EXISTS (SELECT 1 FROM list_acl WHERE list_id=lists.id AND user_id!=?)""",
            (list_id, user_id, user_id),
        ).fetchone()
        if private_list is None:
            raise HTTPException(409, "Add private catalog products to a list only you own and use.")

    @app.get("/lists", response_class=HTMLResponse)
    async def lists_page(
        request: Request, user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> Any:
        items = accessible_lists(
            settings.state_db, str(user["id"]), is_admin=bool(user["is_admin"])
        )
        return templates.TemplateResponse(
            request,
            "lists.html",
            {"user": user, "lists": items, "local_mode": settings.local_mode},
        )

    @app.post("/lists")
    async def create_list(
        request: Request, name: Annotated[str, Form()], csrf: Annotated[str, Form()],
        region: Annotated[str, Form()] = "global",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        if region not in REGION_LABELS:
            raise HTTPException(422, "Invalid region")
        if not name.strip() or len(name.strip()) > 120:
            raise HTTPException(422, "List name must contain 1–120 characters")
        list_id, timestamp = str(uuid4()), now().isoformat()
        with connect(settings.state_db) as connection, connection:
            connection.execute(
                "INSERT INTO lists VALUES (?, ?, ?, ?, ?, ?)",
                (list_id, user["id"], name.strip(), region, timestamp, timestamp),
            )
        return RedirectResponse(f"/lists/{list_id}", status_code=303)

    @app.get("/lists/{list_id}", response_class=HTMLResponse)
    async def list_page(
        request: Request, list_id: str,
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> Any:
        user_id = str(user["id"])
        selected = list_view(
            settings.state_db, await user_catalog(user_id), list_id, user_id,
            is_admin=bool(user["is_admin"]),
        )
        if selected is None:
            raise HTTPException(404, "Parts list not found")
        return templates.TemplateResponse(
            request,
            "list.html",
            {
                "user": user,
                "list": selected,
                "build_statuses": BUILD_STATUSES,
                "local_mode": settings.local_mode,
                "selection_added": request.query_params.get("selection_added") == "1",
                "owned_project_id": (
                    owned_list_project_id(settings.state_db, list_id, user_id)
                    if selected["role"] == "owner" else None
                ),
            },
        )

    @app.post("/selection/add")
    async def add_selection(
        request: Request,
        product_ids: Annotated[list[str], Form()],
        csrf: Annotated[str, Form()],
        quantity: Annotated[int, Form()] = 1,
        list_id: Annotated[str, Form()] = "",
        list_name: Annotated[str, Form()] = "",
        region: Annotated[str, Form()] = "global",
        source_region: Annotated[str, Form()] = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        """Add catalog selections to an editable list, creating it when requested."""
        check_csrf(request, csrf, user)
        if quantity < 1 or quantity > 100000:
            raise HTTPException(422, "Quantity must be between 1 and 100000")
        normalized_ids = list(
            dict.fromkeys(
                product_id.strip() for product_id in product_ids if product_id.strip()
            )
        )
        if not normalized_ids:
            raise HTTPException(422, "Select at least one product")
        if len(normalized_ids) > 250:
            raise HTTPException(422, "Select no more than 250 products at once")
        catalog_db = await user_catalog(str(user["id"]))
        known_ids = existing_product_ids(catalog_db, normalized_ids)
        missing = [product_id for product_id in normalized_ids if product_id not in known_ids]
        if missing:
            raise HTTPException(404, f"Product not found: {missing[0]}")

        create_new = not list_id or list_id == "__new__"
        if create_new:
            if region not in REGION_LABELS:
                raise HTTPException(422, "Invalid region")
            normalized_name = list_name.strip()
            if not normalized_name or len(normalized_name) > 120:
                raise HTTPException(422, "List name must contain 1–120 characters")
            destination_id = str(uuid4())
            destination_region = region
        else:
            selected = permission(list_id, user)
            destination_id = list_id
            destination_region = str(selected["region"])

        item_region = source_region or destination_region
        if item_region not in REGION_LABELS:
            raise HTTPException(422, "Invalid source region")
        prices = {
            product_id: current_price(catalog_db, product_id, item_region, None)[:2]
            for product_id in normalized_ids
        }
        timestamp = now().isoformat()
        has_private_products = any(value.startswith(PRODUCT_ID_PREFIX) for value in normalized_ids)
        with connect(settings.state_db) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if not create_new and has_private_products:
                require_private_list(connection, destination_id, str(user["id"]))
            if create_new:
                connection.execute(
                    "INSERT INTO lists VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        destination_id,
                        user["id"],
                        normalized_name,
                        destination_region,
                        timestamp,
                        timestamp,
                    ),
                )
            for product_id in normalized_ids:
                price, currency = prices[product_id]
                existing = connection.execute(
                    """SELECT id, quantity FROM list_items WHERE list_id=? AND product_id=?
                       AND source_region=? AND variant_id IS NULL
                       ORDER BY created_at, id LIMIT 1""",
                    (destination_id, product_id, item_region),
                ).fetchone()
                if existing:
                    connection.execute(
                        """UPDATE list_items SET quantity=?, captured_price=?,
                           captured_currency=?, captured_at=?, updated_at=? WHERE id=?""",
                        (
                            int(existing["quantity"]) + quantity,
                            price,
                            currency,
                            timestamp if price else None,
                            timestamp,
                            existing["id"],
                        ),
                    )
                else:
                    connection.execute(
                        """INSERT INTO list_items
                           (id, list_id, product_id, source_region, quantity, captured_price,
                            captured_currency, captured_at, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            str(uuid4()),
                            destination_id,
                            product_id,
                            item_region,
                            quantity,
                            price,
                            currency,
                            timestamp if price else None,
                            timestamp,
                            timestamp,
                        ),
                    )
            connection.execute(
                "UPDATE lists SET updated_at=? WHERE id=?", (timestamp, destination_id)
            )
        return RedirectResponse(
            f"/lists/{destination_id}?selection_added=1", status_code=303
        )

    @app.post("/lists/{list_id}/items")
    async def add_list_item(
        request: Request, list_id: str, product_id: Annotated[str, Form()],
        csrf: Annotated[str, Form()], quantity: Annotated[int, Form()] = 1,
        variant_id: Annotated[str, Form()] = "", notes: Annotated[str, Form()] = "",
        source_region: Annotated[str, Form()] = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        selected = permission(list_id, user)
        if quantity < 1 or quantity > 100000:
            raise HTTPException(422, "Quantity must be between 1 and 100000")
        item_region = source_region or str(selected["region"])
        if item_region not in REGION_LABELS:
            raise HTTPException(422, "Invalid source region")
        catalog_db = await user_catalog(str(user["id"]))
        product = product_detail(catalog_db, product_id, item_region)
        if product is None:
            raise HTTPException(404, "Product not found")
        normalized_variant = variant_id or None
        if normalized_variant and not any(
            item["variant_id"] == normalized_variant
            and item["region"] in {item_region, "global"}
            for item in product["variants"]
        ):
            raise HTTPException(422, "Variant is not available in the selected store region")
        price, currency, _ = current_price(
            catalog_db, product_id, item_region, normalized_variant
        )
        timestamp = now().isoformat()
        with connect(settings.state_db) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if product_id.startswith(PRODUCT_ID_PREFIX):
                require_private_list(connection, list_id, str(user["id"]))
            existing = connection.execute(
                """SELECT id, quantity FROM list_items WHERE list_id=? AND product_id=?
                   AND source_region=? AND variant_id IS ? ORDER BY created_at, id LIMIT 1""",
                (list_id, product_id, item_region, normalized_variant),
            ).fetchone()
            if existing:
                connection.execute(
                    """UPDATE list_items SET quantity=?, notes=?, captured_price=?,
                       captured_currency=?, captured_at=?, updated_at=? WHERE id=?""",
                    (int(existing["quantity"]) + quantity, notes, price, currency,
                     timestamp if price else None, timestamp, existing["id"]),
                )
            else:
                connection.execute(
                    """INSERT INTO list_items
                       (id, list_id, product_id, variant_id, source_region, quantity, notes,
                        captured_price, captured_currency, captured_at, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        str(uuid4()), list_id, product_id, normalized_variant, item_region,
                        quantity, notes, price, currency, timestamp if price else None,
                        timestamp, timestamp,
                    ),
                )
            connection.execute(
                "UPDATE lists SET updated_at=? WHERE id=?", (timestamp, list_id)
            )
        return RedirectResponse(f"/lists/{list_id}", status_code=303)

    @app.post("/lists/{list_id}/items/{item_id}")
    async def update_list_item(
        request: Request, list_id: str, item_id: str, csrf: Annotated[str, Form()],
        quantity: Annotated[int, Form()], notes: Annotated[str, Form()] = "",
        remove: Annotated[bool, Form()] = False,
        project_id: Annotated[str, Form(max_length=100)] = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        permission(list_id, user)
        destination = list_mutation_destination(
            settings.state_db, list_id, str(user["id"]), project_id,
        )
        if not remove and (quantity < 1 or quantity > 100000):
            raise HTTPException(422, "Quantity must be between 1 and 100000")
        with connect(settings.state_db) as connection, connection:
            if remove:
                cursor = connection.execute(
                    "DELETE FROM list_items WHERE id=? AND list_id=?", (item_id, list_id)
                )
            else:
                cursor = connection.execute(
                    """UPDATE list_items SET quantity=?, notes=?, updated_at=?
                       WHERE id=? AND list_id=?""",
                    (quantity, notes, now().isoformat(), item_id, list_id),
                )
                connection.execute(
                    """UPDATE list_item_progress
                       SET completed_quantity=MIN(completed_quantity, ?), updated_at=?
                       WHERE item_id=?""", (quantity, now().isoformat(), item_id),
                )
            if cursor.rowcount != 1:
                raise HTTPException(404, "List item not found")
            connection.execute(
                "UPDATE lists SET updated_at=? WHERE id=?", (now().isoformat(), list_id)
            )
        return RedirectResponse(destination, status_code=303)

    @app.post("/lists/{list_id}/build")
    async def update_build(
        request: Request, list_id: str, csrf: Annotated[str, Form()],
        build_status: Annotated[str, Form()], notes: Annotated[str, Form()] = "",
        project_id: Annotated[str, Form(max_length=100)] = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        permission(list_id, user)
        destination = list_mutation_destination(
            settings.state_db, list_id, str(user["id"]), project_id,
        )
        if build_status not in BUILD_STATUSES or len(notes) > 10000:
            raise HTTPException(422, "Invalid build status or notes exceed 10000 characters")
        timestamp = now().isoformat()
        with connect(settings.state_db) as connection, connection:
            connection.execute(
                """INSERT INTO list_builds VALUES (?, ?, ?, ?)
                   ON CONFLICT(list_id) DO UPDATE SET status=excluded.status,
                   notes=excluded.notes, updated_at=excluded.updated_at""",
                (list_id, build_status, notes, timestamp),
            )
            connection.execute("UPDATE lists SET updated_at=? WHERE id=?", (timestamp, list_id))
        return RedirectResponse(f"{destination}#build-progress", status_code=303)

    @app.post("/lists/{list_id}/items/{item_id}/progress")
    async def update_item_progress(
        request: Request, list_id: str, item_id: str, csrf: Annotated[str, Form()],
        completed_quantity: Annotated[int, Form()],
        project_id: Annotated[str, Form(max_length=100)] = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        permission(list_id, user)
        destination = list_mutation_destination(
            settings.state_db, list_id, str(user["id"]), project_id,
        )
        timestamp = now().isoformat()
        with connect(settings.state_db) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            item = connection.execute(
                "SELECT quantity FROM list_items WHERE id=? AND list_id=?", (item_id, list_id)
            ).fetchone()
            if item is None:
                raise HTTPException(404, "List item not found")
            if not 0 <= completed_quantity <= item["quantity"]:
                raise HTTPException(
                    422, "Completed quantity must be between zero and list quantity"
                )
            connection.execute(
                """INSERT INTO list_item_progress VALUES (?, ?, ?)
                   ON CONFLICT(item_id) DO UPDATE SET
                   completed_quantity=excluded.completed_quantity,
                   updated_at=excluded.updated_at""",
                (item_id, completed_quantity, timestamp),
            )
            connection.execute("UPDATE lists SET updated_at=? WHERE id=?", (timestamp, list_id))
        return RedirectResponse(f"{destination}#item-{item_id}", status_code=303)

    @app.post("/lists/{list_id}/steps")
    async def add_build_step(
        request: Request, list_id: str, csrf: Annotated[str, Form()],
        label: Annotated[str, Form()],
        project_id: Annotated[str, Form(max_length=100)] = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        permission(list_id, user)
        destination = list_mutation_destination(
            settings.state_db, list_id, str(user["id"]), project_id,
        )
        if not 1 <= len(label.strip()) <= 240:
            raise HTTPException(422, "Step must contain 1–240 characters")
        timestamp = now().isoformat()
        with connect(settings.state_db) as connection, connection:
            connection.execute(
                "INSERT INTO build_steps VALUES (?, ?, ?, 0, NULL, ?, ?)",
                (str(uuid4()), list_id, label.strip(), timestamp, timestamp),
            )
            connection.execute("UPDATE lists SET updated_at=? WHERE id=?", (timestamp, list_id))
        return RedirectResponse(f"{destination}#build-steps", status_code=303)

    @app.post("/lists/{list_id}/steps/{step_id}")
    async def update_build_step(
        request: Request, list_id: str, step_id: str, csrf: Annotated[str, Form()],
        completed: Annotated[bool, Form()] = False, remove: Annotated[bool, Form()] = False,
        project_id: Annotated[str, Form(max_length=100)] = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        permission(list_id, user)
        destination = list_mutation_destination(
            settings.state_db, list_id, str(user["id"]), project_id,
        )
        timestamp = now().isoformat()
        with connect(settings.state_db) as connection, connection:
            if remove:
                cursor = connection.execute(
                    "DELETE FROM build_steps WHERE id=? AND list_id=?", (step_id, list_id)
                )
            else:
                cursor = connection.execute(
                    """UPDATE build_steps SET completed=?, completed_at=?, updated_at=?
                       WHERE id=? AND list_id=?""",
                    (completed, timestamp if completed else None, timestamp, step_id, list_id),
                )
            if cursor.rowcount != 1:
                raise HTTPException(404, "Build step not found")
            connection.execute("UPDATE lists SET updated_at=? WHERE id=?", (timestamp, list_id))
        return RedirectResponse(f"{destination}#build-steps", status_code=303)

    @app.post("/lists/{list_id}/refresh-prices")
    async def refresh_prices(
        request: Request, list_id: str, csrf: Annotated[str, Form()],
        project_id: Annotated[str, Form(max_length=100)] = "",
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        selected = permission(list_id, user)
        user_id = str(user["id"])
        destination = list_mutation_destination(settings.state_db, list_id, user_id, project_id)
        catalog_db = await user_catalog(user_id)
        with connect(settings.state_db) as connection:
            items = connection.execute(
                "SELECT * FROM list_items WHERE list_id=?", (list_id,)
            ).fetchall()
            with connection:
                for item in items:
                    if item["product_id"].startswith(PRODUCT_ID_PREFIX) and (
                        selected["owner_id"] != user_id
                    ):
                        continue
                    price, currency, _ = current_price(
                        catalog_db, item["product_id"], item["source_region"],
                        item["variant_id"],
                    )
                    connection.execute(
                        """UPDATE list_items SET captured_price=?, captured_currency=?,
                           captured_at=?, updated_at=? WHERE id=?""",
                        (price, currency, now().isoformat() if price else None,
                         now().isoformat(), item["id"]),
                    )
        return RedirectResponse(destination, status_code=303)

    @app.post("/lists/{list_id}/share")
    async def share_list(
        request: Request, list_id: str, username: Annotated[str, Form()],
        role: Annotated[str, Form()], csrf: Annotated[str, Form()],
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> RedirectResponse:
        check_csrf(request, csrf, user)
        permission(list_id, user, owner=True)
        if role not in {"viewer", "editor", "remove"}:
            raise HTTPException(422, "Invalid sharing role")
        with connect(settings.state_db) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            target = connection.execute(
                "SELECT id FROM users WHERE username=? COLLATE NOCASE AND active=1", (username,)
            ).fetchone()
            if target is None:
                raise HTTPException(404, "User not found")
            if role == "remove":
                connection.execute(
                    "DELETE FROM list_acl WHERE list_id=? AND user_id=?", (list_id, target["id"])
                )
            else:
                private_product = connection.execute(
                    "SELECT 1 FROM list_items WHERE list_id=? AND product_id GLOB ? LIMIT 1",
                    (list_id, PRODUCT_ID_PREFIX + "*"),
                ).fetchone()
                if private_product:
                    raise HTTPException(409, "This list contains private catalog products.")
                connection.execute(
                    """INSERT INTO list_acl VALUES (?, ?, ?)
                       ON CONFLICT(list_id,user_id) DO UPDATE SET role=excluded.role""",
                    (list_id, target["id"], role),
                )
        return RedirectResponse(f"/lists/{list_id}", status_code=303)

    @app.get("/lists/{list_id}/export")
    async def export_parts_list(
        list_id: str,
        format: str = "csv",  # noqa: A002
        include_images: bool = False,
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> Response:
        user_id = str(user["id"])
        catalog_db = await user_catalog(user_id)
        selected = list_view(
            settings.state_db,
            catalog_db,
            list_id,
            user_id,
            is_admin=bool(user["is_admin"]),
        )
        if selected is None:
            raise HTTPException(404, "Parts list not found")
        safe_name = re.sub(r"[\x00-\x1f\x7f]", "", str(selected["name"]))
        filename = f"{safe_name}.{format}"
        fallback = re.sub(r"[^A-Za-z0-9._ -]", "_", filename) or f"parts-list.{format}"
        headers = {
            "Cache-Control": "private, no-store",
            "Content-Disposition": (
                f'attachment; filename="{fallback}"; '
                f"filename*=UTF-8''{quote(filename, safe='')}"
            ),
        }
        if format == "zip":
            if not project_export_slot.acquire(blocking=False):
                raise HTTPException(
                    503, "Another project export is in progress. Try again shortly.",
                    headers={"Retry-After": "5"},
                )
            try:
                try:
                    archive = await run_in_threadpool(
                        build_project_archive, replace(settings, catalog_db=catalog_db), selected,
                        include_images=include_images, user_id=user_id,
                    )
                except ProjectExportError as error:
                    raise HTTPException(409, str(error)) from error
                except OSError as error:
                    if error.errno in {errno.ENOSPC, errno.EDQUOT, errno.EFBIG}:
                        raise HTTPException(
                            507, "Insufficient temporary storage for this project export."
                        ) from error
                    raise HTTPException(
                        409, "A local file became unavailable during export. Please try again."
                    ) from error
            except BaseException:
                project_export_slot.release()
                raise
            return LimitedFileResponse(
                archive, project_export_slot, headers, media_type="application/zip",
            )
        try:
            content, media_type = export_list(selected, format)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return Response(
            content,
            media_type=media_type,
            headers=headers,
        )

    def login_form(
        request: Request, error: str | None = None, status_code: int = 200
    ) -> Response:
        raw = request.cookies.get(login_cookie, "")
        if not LOGIN_TOKEN.fullmatch(raw):
            raw = token()
        response = templates.TemplateResponse(
            request, "login.html", {"csrf": raw, "error": error},
            status_code=status_code, headers=PRIVATE_NO_STORE,
        )
        response.set_cookie(
            login_cookie, raw, max_age=int(LOGIN_WINDOW.total_seconds()),
            httponly=True, secure=settings.secure_cookies, samesite="strict",
        )
        return response

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request) -> Response:
        if settings.local_mode:
            return RedirectResponse("/", status_code=303)
        return login_form(request)

    @app.post("/login")
    def login(
        request: Request,
        username: Annotated[str, Form()],
        password: Annotated[str, Form()],
        csrf: Annotated[str, Form()] = "",
        remember_me: Annotated[bool, Form()] = False,
    ) -> Response:
        if settings.local_mode:
            raise HTTPException(404, "Login is disabled in the local app")
        login_token = request.cookies.get(login_cookie, "")
        if (
            not LOGIN_TOKEN.fullmatch(login_token)
            or not LOGIN_TOKEN.fullmatch(csrf)
            or not secrets.compare_digest(login_token, csrf)
        ):
            return login_form(request, "Sign-in form expired. Please try again.", 403)

        identity = f"{request.client.host if request.client else 'unknown'}:{username.casefold()}"
        with connect(settings.state_db) as connection:
            attempt = connection.execute(
                "SELECT * FROM login_attempts WHERE identity = ?", (identity,)
            ).fetchone()
            if attempt and attempt["blocked_until"] and (
                attempt["blocked_until"] > now().isoformat()
            ):
                return login_form(request, "Too many attempts; try again later.", 429)
            user = connection.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE AND active = 1", (username,)
            ).fetchone()
            if user is None or not verify_password(str(user["password_hash"]), password):
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    clock = now()
                    attempt = connection.execute(
                        "SELECT * FROM login_attempts WHERE identity = ?", (identity,)
                    ).fetchone()
                    if attempt and attempt["blocked_until"] and (
                        attempt["blocked_until"] > clock.isoformat()
                    ):
                        return login_form(request, "Too many attempts; try again later.", 429)

                    in_window = attempt and attempt["blocked_until"] is None and (
                        attempt["window_started"] > (clock - LOGIN_WINDOW).isoformat()
                    )
                    failures = int(attempt["failures"]) + 1 if in_window else 1
                    started = attempt["window_started"] if in_window else clock.isoformat()
                    blocked = (
                        (clock + LOGIN_WINDOW).isoformat()
                        if failures >= LOGIN_ATTEMPT_LIMIT else None
                    )
                    connection.execute(
                        """INSERT INTO login_attempts VALUES (?, ?, ?, ?)
                           ON CONFLICT(identity) DO UPDATE SET failures=excluded.failures,
                           window_started=excluded.window_started,
                           blocked_until=excluded.blocked_until""",
                        (identity, failures, started, blocked),
                    )
                return login_form(request, "Invalid username or password.", 401)
            raw, csrf = token(), token()
            session_lifetime = (
                REMEMBERED_SESSION_LIFETIME if remember_me else SESSION_LIFETIME
            )
            with connection:
                connection.execute("DELETE FROM login_attempts WHERE identity = ?", (identity,))
                connection.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
                    (
                        token_hash(raw, settings.secret_key),
                        user["id"],
                        csrf,
                        (now() + session_lifetime).isoformat(),
                        now().isoformat(),
                    ),
                )
        response = RedirectResponse("/", status_code=303, headers=PRIVATE_NO_STORE)
        response.set_cookie(
            SESSION_COOKIE,
            raw,
            httponly=True,
            secure=settings.secure_cookies,
            samesite="lax",
            max_age=(int(session_lifetime.total_seconds()) if remember_me else None),
        )
        response.delete_cookie(
            login_cookie, secure=settings.secure_cookies, httponly=True, samesite="strict"
        )
        return response

    @app.post("/logout")
    async def logout(
        request: Request,
        csrf: Annotated[str, Form()],
        user: sqlite3.Row = Depends(require_user),  # noqa: B008
    ) -> Any:
        if settings.local_mode:
            return RedirectResponse("/", status_code=303)
        check_csrf(request, csrf, user)
        with connect(settings.state_db) as connection, connection:
            for cookie in (SESSION_COOKIE, LEGACY_SESSION_COOKIE):
                raw = request.cookies.get(cookie, "")
                connection.execute(
                    "DELETE FROM sessions WHERE token_hash = ? AND user_id = ?",
                    (token_hash(raw, settings.secret_key), str(user["id"])),
                )
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE)
        response.delete_cookie(LEGACY_SESSION_COOKIE)
        return response

    @app.get("/invite/{raw_token}", response_class=HTMLResponse)
    async def invite_page(request: Request, raw_token: str) -> Any:
        if settings.local_mode:
            raise HTTPException(404, "Invitations are disabled in the local app")
        with connect(settings.state_db) as connection:
            invite = connection.execute(
                "SELECT * FROM invites WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                (token_hash(raw_token, settings.secret_key), now().isoformat()),
            ).fetchone()
        if invite is None:
            raise HTTPException(404, "Invitation is invalid or expired")
        return templates.TemplateResponse(request, "invite.html", {"error": None})

    @app.post("/invite/{raw_token}")
    async def accept_invite(
        request: Request,
        raw_token: str,
        username: Annotated[str, Form()],
        password: Annotated[str, Form()],
    ) -> Any:
        if settings.local_mode:
            raise HTTPException(404, "Invitations are disabled in the local app")
        if len(username.strip()) < 3 or len(password) < 12:
            return templates.TemplateResponse(
                request,
                "invite.html",
                {
                    "error": "Use a 3+ character name and 12+ character password.",
                },
                status_code=422,
            )
        hashed = token_hash(raw_token, settings.secret_key)
        with connect(settings.state_db) as connection, connection:
            invite = connection.execute(
                "SELECT * FROM invites WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                (hashed, now().isoformat()),
            ).fetchone()
            if invite is None:
                raise HTTPException(404, "Invitation is invalid or expired")
            user_id = str(uuid4())
            try:
                connection.execute(
                    "INSERT INTO users VALUES (?, ?, ?, 0, 1, ?)",
                    (user_id, username.strip(), PASSWORDS.hash(password), now().isoformat()),
                )
            except sqlite3.IntegrityError as error:
                raise HTTPException(409, "Username is already in use") from error
            redeemed_at = now().isoformat()
            updated = connection.execute(
                """UPDATE invites SET used_at = ?, used_by = ?
                   WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?""",
                (redeemed_at, user_id, hashed, redeemed_at),
            )
            if updated.rowcount != 1:
                raise HTTPException(404, "Invitation is invalid or expired")
        return RedirectResponse("/login", status_code=303)

    app.state.current_user = current_user
    app.state.require_user = require_user
    app.state.check_csrf = check_csrf
    return app


app = create_app()
