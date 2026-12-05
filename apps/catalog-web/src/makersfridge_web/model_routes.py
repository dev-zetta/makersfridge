from __future__ import annotations

import re
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from io import BytesIO
from threading import BoundedSemaphore
from typing import Annotated, Literal
from urllib.parse import quote, urlencode

from anyio import fail_after
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.types import Message, Receive, Scope, Send

from makersfridge.model_files import MAX_MODEL_BYTES
from makersfridge.model_submission import ModelSubmission, write_model_submission
from makersfridge_web import model_library
from makersfridge_web.config import Settings

SKILL_IMPORT_PATH = "/api/models/import"
MAX_UPLOAD_BYTES = MAX_MODEL_BYTES + 64 * 1024
UPLOAD_DEADLINE_SECONDS = 120
PAGE_SIZE = 50
User = sqlite3.Row | dict[str, object]
LibraryView = Literal["mine", "published"]


def text_field(form: FormData, name: str) -> str:
    values = form.getlist(name)
    if not values:
        return ""
    if len(values) != 1 or not isinstance(values[0], str):
        raise HTTPException(422, f"Invalid {name} field")
    return values[0]


def bounded_upload(request: Request) -> Request:
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != (
        "multipart/form-data"
    ):
        raise HTTPException(415, "Send the CAD file as multipart form data")
    declared_size = request.headers.get("content-length")
    if declared_size is not None:
        if not re.fullmatch(r"[0-9]{1,16}", declared_size):
            raise HTTPException(400, "Invalid content length")
        if int(declared_size) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "CAD files are limited to 32 MiB")
    received = 0

    async def receive() -> Message:
        nonlocal received
        message = await request.receive()
        if message["type"] == "http.request":
            received += len(message.get("body", b""))
            if received > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "CAD files are limited to 32 MiB")
        return message

    return Request(request.scope, receive)


class ModelAttachmentResponse(StreamingResponse):
    def __init__(
        self, content: bytes, filename: str, media_type: str, slot: BoundedSemaphore,
    ) -> None:
        self.slot = slot
        super().__init__(
            self.chunks(content),
            media_type=media_type,
            headers={
                "Cache-Control": "private, no-store",
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
                "Content-Length": str(len(content)),
            },
        )

    @staticmethod
    async def chunks(content: bytes) -> AsyncIterator[bytes]:
        chunk_size = 64 * 1024
        for offset in range(0, len(content), chunk_size):
            yield content[offset : offset + chunk_size]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.slot.release()


def model_router(
    settings: Settings,
    templates: Jinja2Templates,
    require_user: Callable[[Request], Awaitable[User]],
    check_csrf: Callable[[Request, str, User], None],
) -> APIRouter:
    router = APIRouter()
    state_db = settings.state_db
    upload_slots = BoundedSemaphore()
    download_slots = BoundedSemaphore(4)

    def library_page(
        request: Request,
        user: User,
        view: LibraryView = "mine",
        q: str = "",
        page: int = 1,
        *,
        import_code: str | None = None,
        error: str | None = None,
        status_code: int = 200,
    ) -> Response:
        models = model_library.list_models(
            state_db, str(user["id"]), published=view == "published",
            query=q, limit=PAGE_SIZE + 1, offset=(page - 1) * PAGE_SIZE,
        )

        def page_url(number: int) -> str:
            return f"/models?{urlencode({'view': view, 'q': q, 'page': number})}"

        return templates.TemplateResponse(
            request, "models.html", {
                "user": user, "local_mode": settings.local_mode,
                "models": models[:PAGE_SIZE], "view": view, "query": q,
                "previous": page_url(page - 1) if page > 1 else None,
                "next": page_url(page + 1) if len(models) > PAGE_SIZE else None,
                "page": page, "import_code": import_code, "error": error,
                "app_origin": str(request.base_url).rstrip("/"),
            }, status_code=status_code,
        )

    @router.get("/models", response_class=HTMLResponse)
    def model_index(
        request: Request, view: LibraryView = "mine",
        q: Annotated[str, Query(max_length=120)] = "",
        page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        return library_page(request, user, view, q, page)

    async def import_file(
        request: Request, owner: str, *, user: User | None = None,
        import_code: str | None = None,
    ) -> model_library.LibraryModel:
        upload = bounded_upload(request)
        if not upload_slots.acquire(blocking=False):
            raise HTTPException(503, "Model imports are busy. Try again shortly.")
        try:
            with fail_after(UPLOAD_DEADLINE_SECONDS):
                async with upload.form(max_files=1, max_fields=3, max_part_size=8192) as form:
                    if user is not None:
                        check_csrf(request, text_field(form, "csrf"), user)
                    files = form.getlist("file")
                    if len(files) != 1 or not isinstance(files[0], UploadFile):
                        raise HTTPException(422, "Choose one CAD file to import")
                    file = files[0]
                    filename = file.filename or ""
                    title = text_field(form, "name")
                    description = text_field(form, "description")
                    content = await file.read(MAX_MODEL_BYTES + 1)
            return await run_in_threadpool(
                model_library.import_model, state_db, owner, filename, content,
                title=title, description=description, import_token=import_code,
            )
        except TimeoutError as error:
            raise HTTPException(408, "Model upload timed out. Try again.") from error
        except model_library.ModelLibraryError as error:
            raise HTTPException(error.status_code, str(error)) from error
        finally:
            upload_slots.release()

    @router.post("/models/import")
    async def model_upload(
        request: Request, user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        try:
            model = await import_file(request, str(user["id"]), user=user)
        except HTTPException as error:
            if error.status_code == 403:
                raise
            return await run_in_threadpool(
                library_page, request, user, error=str(error.detail),
                status_code=error.status_code,
            )
        return RedirectResponse(f"/models/{model['id']}", status_code=303)

    @router.post(SKILL_IMPORT_PATH, status_code=201)
    async def skill_import(request: Request) -> JSONResponse:
        values = request.headers.getlist("authorization")
        code = values[0][7:] if len(values) == 1 and values[0].startswith("Bearer ") else ""
        owner = None
        if code:
            owner = await run_in_threadpool(model_library.import_token_owner, state_db, code)
        if owner is None:
            raise HTTPException(
                401, "Import code is invalid, expired or already used",
                headers={"WWW-Authenticate": "Bearer"},
            )
        model = await import_file(request, owner, import_code=code)
        url = f"/models/{model['id']}"
        return JSONResponse({
            "id": model["id"], "name": model["title"], "filename": model["filename"],
            "sha256": model["sha256"], "size": model["size"], "url": url, "published": False,
        }, status_code=201, headers={"Location": url})

    @router.post("/models/import-code", response_class=HTMLResponse)
    def model_import_code(
        request: Request, csrf: Annotated[str, Form()],
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        check_csrf(request, csrf, user)
        code = model_library.create_import_token(state_db, str(user["id"]))
        return library_page(request, user, import_code=code)

    @router.get("/models/{model_id}", response_class=HTMLResponse)
    def model_details(
        request: Request, model_id: str, user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        owner = str(user["id"])
        model = model_library.get_model(state_db, model_id, owner)
        if model is None:
            raise HTTPException(404, "Model not found")
        return templates.TemplateResponse(
            request, "model.html", {
                "user": user, "local_mode": settings.local_mode, "model": model,
                "can_manage": model["owner_id"] == owner,
            },
        )

    def model_attachment(
        model_id: str, owner: str, *, submission: bool = False,
    ) -> Response:
        if not download_slots.acquire(blocking=False):
            raise HTTPException(503, "Model downloads are busy. Try again shortly.")
        try:
            result = model_library.download_model(state_db, model_id, owner, owner_only=submission)
            if result is None:
                raise HTTPException(404, "Model not found")
            model, content = result
            if not submission:
                return ModelAttachmentResponse(
                    content, model["filename"], model["media_type"], download_slots,
                )
            metadata = ModelSubmission(
                id=model["id"], name=model["title"], description=model["description"],
                filename=model["filename"], size=model["size"], sha256=model["sha256"],
            )
            bundle = BytesIO()
            write_model_submission(bundle, metadata, content)
            return ModelAttachmentResponse(
                bundle.getvalue(), f"model-submission-{model_id}.zip",
                "application/zip", download_slots,
            )
        except BaseException:
            download_slots.release()
            raise

    @router.get("/models/{model_id}/download")
    def model_download(
        model_id: str, user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        return model_attachment(model_id, str(user["id"]))

    @router.get("/models/{model_id}/submission")
    def model_submission(
        model_id: str, user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        return model_attachment(model_id, str(user["id"]), submission=True)

    @router.post("/models/{model_id}/visibility")
    def model_visibility(
        request: Request, model_id: str,
        published: Annotated[bool, Form()], csrf: Annotated[str, Form()],
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        check_csrf(request, csrf, user)
        if not model_library.set_published(state_db, model_id, str(user["id"]), published):
            raise HTTPException(404, "Model not found")
        return RedirectResponse(f"/models/{model_id}", status_code=303)

    @router.post("/models/{model_id}/delete")
    def model_remove(
        request: Request, model_id: str, csrf: Annotated[str, Form()],
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        check_csrf(request, csrf, user)
        if not model_library.delete_model(state_db, model_id, str(user["id"])):
            raise HTTPException(404, "Model not found")
        return RedirectResponse("/models", status_code=303)

    return router
