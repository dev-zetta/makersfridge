from __future__ import annotations

import json
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from makersfridge_web.builds import BUILD_STATUSES
from makersfridge_web.config import Settings
from makersfridge_web.parts import list_view
from makersfridge_web.security import now
from makersfridge_web.state import connect

User = sqlite3.Row | dict[str, object]
TEXT_LIMITS = {"name": 120, "description": 4000, "notes": 8000, "printer": 120, "material": 120}
MAX_LINKS = 20
MAX_LINK_LENGTH = 2048
MAX_LINKS_TEXT = (MAX_LINK_LENGTH + 2) * MAX_LINKS


class ProjectForm(BaseModel):
    csrf: str
    name: str = ""
    description: str = ""
    notes: str = ""
    printer: str = ""
    material: str = ""
    links: str = ""
    list_id: str = ""

    def draft(self) -> dict[str, str]:
        return {
            **{field: getattr(self, field)[:limit] for field, limit in TEXT_LIMITS.items()},
            "links": self.links[:MAX_LINKS_TEXT],
            "list_id": self.list_id[:100],
        }

    def metadata(self) -> dict[str, str]:
        fields = {field: getattr(self, field).strip() for field in TEXT_LIMITS}
        if not fields["name"]:
            raise HTTPException(422, "Enter a project name")
        if len(self.list_id.strip()) > 100:
            raise HTTPException(422, "Invalid parts list")
        for field, limit in TEXT_LIMITS.items():
            if len(fields[field]) > limit:
                raise HTTPException(422, f"Project {field} must have at most {limit} characters")
        if len(self.links) > MAX_LINKS_TEXT:
            raise HTTPException(422, f"Use up to {MAX_LINKS} links of {MAX_LINK_LENGTH} characters")
        links = [line.strip() for line in self.links.splitlines() if line.strip()]
        if len(links) > MAX_LINKS:
            raise HTTPException(422, f"Use up to {MAX_LINKS} links")
        if not all(valid_link(link) for link in links):
            raise HTTPException(422, "Enter one valid HTTP(S) URL per line")
        return {**fields, "links_json": json.dumps(links)}


def valid_link(link: str) -> bool:
    if len(link) > MAX_LINK_LENGTH or "\\" in link or any(
        character.isspace() or ord(character) < 32 or ord(character) == 127 for character in link
    ):
        return False
    try:
        url = urlsplit(link)
        port = url.port
        return (
            url.scheme in {"http", "https"} and bool(url.hostname) and url.username is None
            and (port is None or port > 0)
        )
    except ValueError:
        return False


def owned_project(state_db: Path, project_id: str, owner: str) -> dict[str, object]:
    with connect(state_db) as connection:
        row = connection.execute(
            """SELECT projects.*, lists.name list_name, lists.region list_region
               FROM projects JOIN lists ON lists.id=projects.list_id
               WHERE projects.id=? AND lists.owner_id=?""",
            (project_id, owner),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Project not found")
    project = dict(row)
    project["links"] = json.loads(project.pop("links_json"))
    return project


def list_mutation_destination(state_db: Path, list_id: str, owner: str, project_id: str) -> str:
    if not project_id:
        return f"/lists/{list_id}"
    if owned_list_project_id(state_db, list_id, owner) != project_id:
        raise HTTPException(404, "Project not found")
    return f"/projects/{project_id}"


def owned_list_project_id(state_db: Path, list_id: str, owner: str) -> str | None:
    with connect(state_db) as connection:
        row = connection.execute(
            """SELECT projects.id FROM projects JOIN lists ON lists.id=projects.list_id
               WHERE projects.list_id=? AND lists.owner_id=?""",
            (list_id, owner),
        ).fetchone()
    return str(row["id"]) if row else None


def project_router(
    settings: Settings,
    templates: Jinja2Templates,
    require_user: Callable[[Request], Awaitable[User]],
    check_csrf: Callable[[Request, str, User], None],
    user_catalog: Callable[[str], Awaitable[Path]],
) -> APIRouter:
    router = APIRouter()
    state_db = settings.state_db

    def render_index(
        request: Request, user: User, *, form: ProjectForm | None = None,
        error: str | None = None, status_code: int = 200,
    ) -> Response:
        with connect(state_db) as connection:
            projects = connection.execute(
                """SELECT projects.id, projects.name, projects.description, projects.list_id,
                          projects.updated_at, lists.name list_name, lists.region list_region,
                          COALESCE(list_builds.status, 'planned') build_status
                   FROM projects JOIN lists ON lists.id=projects.list_id
                   LEFT JOIN list_builds ON list_builds.list_id=lists.id
                   WHERE lists.owner_id=?
                   ORDER BY MAX(projects.updated_at, lists.updated_at) DESC, projects.id""",
                (user["id"],),
            ).fetchall()
            available_lists = connection.execute(
                """SELECT lists.id, lists.name, lists.region FROM lists
                   LEFT JOIN projects ON projects.list_id=lists.id
                   WHERE lists.owner_id=? AND projects.id IS NULL
                   ORDER BY lists.updated_at DESC, lists.id""",
                (user["id"],),
            ).fetchall()
        requested_list = request.query_params.get("list_id", "")
        initial_list_id = requested_list if any(
            row["id"] == requested_list for row in available_lists
        ) else ""
        return templates.TemplateResponse(request, "projects.html", {
            "user": user, "local_mode": settings.local_mode,
            "projects": projects, "available_lists": available_lists,
            "build_statuses": BUILD_STATUSES, "error": error,
            "draft": form.draft() if form else None, "initial_list_id": initial_list_id,
        }, status_code=status_code)

    async def render_detail(
        request: Request, user: User, project: dict[str, object], *,
        form: ProjectForm | None = None, error: str | None = None, status_code: int = 200,
    ) -> Response:
        owner = str(user["id"])
        selected = await run_in_threadpool(
            list_view, state_db, await user_catalog(owner), str(project["list_id"]), owner,
        )
        if selected is None or selected["role"] != "owner":
            raise HTTPException(404, "Project not found")
        return templates.TemplateResponse(request, "project.html", {
            "user": user, "local_mode": settings.local_mode,
            "project": project, "list": selected, "build_statuses": BUILD_STATUSES,
            "error": error, "draft": form.draft() if form else None,
        }, status_code=status_code)

    @router.get("/projects", response_class=HTMLResponse)
    def index(request: Request, user: User = Depends(require_user)) -> Response:  # noqa: B008
        return render_index(request, user)

    @router.post("/projects", response_class=HTMLResponse)
    def create(
        request: Request, form: Annotated[ProjectForm, Form()],
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        check_csrf(request, form.csrf, user)
        project_id, timestamp = str(uuid4()), now().isoformat()
        try:
            fields = form.metadata()
            with connect(state_db) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                list_id = form.list_id.strip()
                if list_id:
                    linked = connection.execute(
                        """SELECT projects.id project_id FROM lists
                           LEFT JOIN projects ON projects.list_id=lists.id
                           WHERE lists.id=? AND lists.owner_id=?""",
                        (list_id, user["id"]),
                    ).fetchone()
                    if linked is None:
                        raise HTTPException(404, "Choose a parts list you own")
                    if linked["project_id"] is not None:
                        raise HTTPException(409, "This parts list already belongs to a project")
                else:
                    list_id = str(uuid4())
                    connection.execute(
                        """INSERT INTO lists(id, owner_id, name, region, created_at, updated_at)
                           VALUES (?, ?, 'Project parts', 'global', ?, ?)""",
                        (list_id, user["id"], timestamp, timestamp),
                    )
                connection.execute(
                    """INSERT INTO projects(id, list_id, name, description, notes, printer,
                              material, links_json, created_at, updated_at)
                       VALUES (:id, :list_id, :name, :description, :notes, :printer,
                              :material, :links_json, :timestamp, :timestamp)""",
                    {**fields, "id": project_id, "list_id": list_id, "timestamp": timestamp},
                )
        except HTTPException as error:
            return render_index(
                request, user, form=form, error=str(error.detail), status_code=error.status_code,
            )
        return RedirectResponse(f"/projects/{project_id}", status_code=303)

    @router.get("/projects/{project_id}", response_class=HTMLResponse)
    async def detail(
        request: Request, project_id: str, user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        project = await run_in_threadpool(owned_project, state_db, project_id, str(user["id"]))
        return await render_detail(request, user, project)

    @router.post("/projects/{project_id}", response_class=HTMLResponse)
    async def update(
        request: Request, project_id: str, form: Annotated[ProjectForm, Form()],
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        check_csrf(request, form.csrf, user)
        owner = str(user["id"])
        project = await run_in_threadpool(owned_project, state_db, project_id, owner)
        try:
            fields = form.metadata()
        except HTTPException as error:
            return await render_detail(
                request, user, project, form=form, error=str(error.detail),
                status_code=error.status_code,
            )
        with connect(state_db) as connection, connection:
            result = connection.execute(
                """UPDATE projects SET name=:name, description=:description, notes=:notes,
                          printer=:printer, material=:material, links_json=:links_json,
                          updated_at=:timestamp
                   WHERE id=:id AND list_id IN (SELECT id FROM lists WHERE owner_id=:owner)""",
                {**fields, "id": project_id, "owner": owner, "timestamp": now().isoformat()},
            )
            if result.rowcount != 1:
                raise HTTPException(404, "Project not found")
        return RedirectResponse(f"/projects/{project_id}", status_code=303)

    @router.post("/projects/{project_id}/delete")
    def delete(
        request: Request, project_id: str, csrf: Annotated[str, Form()],
        user: User = Depends(require_user),  # noqa: B008
    ) -> Response:
        check_csrf(request, csrf, user)
        with connect(state_db) as connection, connection:
            result = connection.execute(
                """DELETE FROM projects WHERE id=?
                   AND list_id IN (SELECT id FROM lists WHERE owner_id=?)""",
                (project_id, user["id"]),
            )
            if result.rowcount != 1:
                raise HTTPException(404, "Project not found")
        return RedirectResponse("/projects", status_code=303)

    return router
