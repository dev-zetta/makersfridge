import io
import json
import sqlite3
import zipfile
from pathlib import Path

import httpx
import pytest
from makersfridge_web.app import LOCAL_USER_ID, create_app
from makersfridge_web.config import DesktopAccess, Settings
from makersfridge_web.security import PASSWORDS, now, token_hash
from makersfridge_web.state import MIGRATIONS, connect
from test_auth import submit_login
from test_catalog import make_catalog, make_settings
from test_projects import csrf, logged_in, new_list


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_project_uses_the_linked_lists_live_build_and_parts(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    async with logged_in(settings) as owner:
        list_id, item_id = await new_list(owner, settings)
        list_path = f"/lists/{list_id}"
        token = csrf(settings)
        created = await owner.post("/projects", data={
            "csrf": token, "list_id": list_id, "name": "Private test bench",
            "notes": "Keep private",
            "description": "Fit check", "printer": "P1S", "material": "PETG",
            "links": "https://example.com/design\r\nhttp://example.org/setup",
        })
        assert created.status_code == 303
        project_path = created.headers["location"]
        project_id = project_path.rsplit("/", 1)[-1]
        assert (await owner.get("/projects")).status_code == 200
        detail = await owner.get(project_path)
        assert detail.status_code == 200
        assert detail.headers["cache-control"] == "private, no-store"
        assert "Private test bench" in detail.text
        assert "https://example.com/design" in detail.text
        assert "P1S" in detail.text and "PETG" in detail.text
        assert "Power Distribution Board" in detail.text
        direct = await owner.get(list_path)
        assert project_path in direct.text
        assert "Keep private" not in direct.text

        duplicate = await owner.post("/projects", data={
            "csrf": token, "name": "Duplicate", "list_id": list_id,
        })
        assert duplicate.status_code == 409
        assert "Duplicate" in duplicate.text

        assert (await owner.post(project_path, data={
            "csrf": token, "name": "Edited project", "notes": "Revised private notes",
        })).status_code == 303
        with connect(settings.state_db) as connection:
            assert tuple(connection.execute(
                "SELECT name, notes, printer, material, links_json FROM projects WHERE id=?",
                (project_id,),
            ).fetchone()) == ("Edited project", "Revised private notes", "", "", "[]")
            assert connection.execute("SELECT name FROM lists WHERE id=?", (list_id,)).fetchone()[
                "name"
            ] == "Clock build"

        project_form = {"csrf": token, "project_id": project_id}
        for endpoint, fragment, data in [
            ("build", "#build-progress", {"build_status": "in_progress", "notes": "Print started"}),
            ("steps", "#build-steps", {"label": "Fit the screws"}),
            (f"items/{item_id}", "", {"quantity": "4", "notes": "Keep spares"}),
            (f"items/{item_id}/progress", f"#item-{item_id}", {"completed_quantity": "2"}),
            ("refresh-prices", "", {}),
        ]:
            result = await owner.post(f"{list_path}/{endpoint}", data={**project_form, **data})
            assert result.status_code == 303
            assert result.headers["location"] == f"{project_path}{fragment}"
        with connect(settings.state_db) as connection:
            step_id = connection.execute(
                "SELECT id FROM build_steps WHERE list_id=?", (list_id,),
            ).fetchone()["id"]
        completed = await owner.post(f"{list_path}/steps/{step_id}", data={
            **project_form, "completed": "true",
        })
        assert completed.headers["location"] == f"{project_path}#build-steps"
        for path in (project_path, list_path):
            current = await owner.get(path)
            assert "Print started" in current.text and "Fit the screws" in current.text
            assert "Keep spares" in current.text

        deleted = await owner.post(f"{project_path}/delete", data={"csrf": token})
        assert deleted.headers["location"] == "/projects"
        assert (await owner.get(project_path)).status_code == 404
        with connect(settings.state_db) as connection:
            assert connection.execute(
                "SELECT completed_quantity FROM list_item_progress WHERE item_id=?", (item_id,),
            ).fetchone()["completed_quantity"] == 2
            assert connection.execute("SELECT completed FROM build_steps").fetchone()["completed"]


@pytest.mark.anyio
@pytest.mark.parametrize("is_admin", [False, True])
async def test_project_metadata_stays_private_when_the_list_is_shared(
    tmp_path: Path, is_admin: bool,
) -> None:
    settings = make_settings(tmp_path)
    async with logged_in(settings) as owner:
        list_id, _ = await new_list(owner, settings)
        list_path = f"/lists/{list_id}"
        public_name = "Clock build"
        private_name = "PROPRIETARY PROJECT NAME"
        private_note = "PROPRIETARY PROJECT NOTE"
        token = csrf(settings)
        own_project = await owner.post("/projects", data={
            "csrf": token, "name": private_name, "notes": private_note, "list_id": list_id,
        })
        assert own_project.status_code == 303
        project_path = own_project.headers["location"]
        project_id = project_path.rsplit("/", 1)[-1]

        another_project = await owner.post("/projects", data={"csrf": token, "name": "Second"})
        other_id = another_project.headers["location"].rsplit("/", 1)[-1]
        result = await owner.post(f"{list_path}/build", data={
            "csrf": token, "build_status": "paused", "project_id": other_id,
        })
        assert result.status_code == 404
        with connect(settings.state_db) as connection, connection:
            assert connection.execute("SELECT COUNT(*) FROM list_builds").fetchone()[0] == 0
            connection.execute(
                "INSERT INTO users VALUES ('member', 'member', ?, ?, 1, ?)",
                (PASSWORDS.hash("member secure password"), is_admin, now().isoformat()),
            )
            connection.execute("INSERT INTO list_acl VALUES (?, 'member', 'editor')", (list_id,))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(settings)), base_url="http://test",
    ) as member:
        assert (await submit_login(member, "member", "member secure password")).status_code == 303
        token = csrf(settings, "member")
        for path in ("/projects", "/lists", list_path):
            page = await member.get(path)
            assert page.status_code == 200
            assert private_name not in page.text and private_note not in page.text
            assert project_path not in page.text
        assert public_name in (await member.get(list_path)).text
        assert (await member.get(project_path)).status_code == 404
        edit = await member.post(project_path, data={"csrf": token, "name": "edit"})
        assert edit.status_code == 404
        delete = await member.post(f"{project_path}/delete", data={"csrf": token})
        assert delete.status_code == 404
        assert (await member.post("/projects", data={
            "csrf": token, "name": "Trespass", "list_id": list_id,
        })).status_code == 404
        assert (await member.post(f"{list_path}/build", data={
            "csrf": token, "build_status": "paused", "project_id": project_id,
        })).status_code == 404
        old_action = await member.post(f"{list_path}/build", data={
            "csrf": token, "build_status": "paused",
        })
        assert old_action.headers["location"] == f"{list_path}#build-progress"
        exported = await member.get(f"{list_path}/export?format=zip")
        assert exported.status_code == 200
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            manifest = archive.read("manifest.json")
            assert json.loads(manifest)["schema_version"] == 1
            for entry in archive.namelist():
                data = archive.read(entry)
                assert private_name.encode() not in data and private_note.encode() not in data


@pytest.mark.anyio
async def test_desktop_project_migration_preserves_existing_data(tmp_path: Path) -> None:
    desktop = DesktopAccess(port=8000, token="a" * 64)
    settings = Settings(
        tmp_path, make_catalog(tmp_path), tmp_path / "state.sqlite", "test-secret", False,
        desktop_access=desktop,
    )
    with sqlite3.connect(settings.state_db) as connection:
        connection.executescript("\n".join(MIGRATIONS[:5]))
        connection.execute("PRAGMA user_version=5")
        connection.execute(
            "INSERT INTO users VALUES (?, 'Local user', 'login-disabled', 1, 1, 't1')",
            (LOCAL_USER_ID,),
        )
        connection.execute(
            "INSERT INTO lists VALUES ('legacy', ?, 'Existing list', 'eu', 't1', 't2')",
            (LOCAL_USER_ID,),
        )
        connection.execute(
            """INSERT INTO list_items VALUES ('existing-item', 'legacy', 'ia005-power-board',
               'eu-standard', 3, 'Existing note', '5.99', 'EUR', 't1', 't1', 't2')""",
        )
        connection.execute("INSERT INTO list_builds VALUES ('legacy', 'paused', 'Waiting', 't2')")
        connection.execute("INSERT INTO list_item_progress VALUES ('existing-item', 2, 't2')")
        connection.execute(
            "INSERT INTO build_steps VALUES ('step', 'legacy', 'Fit', 1, 't2', 't1', 't2')",
        )

    token = token_hash("local-csrf", settings.secret_key)
    headers = {"Authorization": f"Bearer {desktop.token}", "Origin": desktop.origin}
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=desktop.origin, headers=headers,
        ) as client,
    ):
        invalid = await client.post("/projects", data={"name": "CSRF", "csrf": "bad"})
        assert invalid.status_code == 403
        for links in ("javascript:alert(1)", "//example.org", "https://name:password@example.org"):
            result = await client.post("/projects", data={
                "name": "Invalid link", "csrf": token, "links": links,
            })
            assert result.status_code == 422
        invalid_text = await client.post("/projects", data={"name": "n" * 121, "csrf": token})
        assert invalid_text.status_code == 422
        with connect(settings.state_db) as connection:
            assert connection.execute("SELECT COUNT(*) FROM lists").fetchone()[0] == 1
        linked = await client.post(
            "/projects", data={"name": "Resumed", "csrf": token, "list_id": "legacy"},
        )
        assert linked.status_code == 303
        new = await client.post(
            "/projects", data={"name": "Empty new project", "csrf": token},
        )
        assert new.status_code == 303

    restarted = create_app(settings)
    async with (
        restarted.router.lifespan_context(restarted),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted), base_url=desktop.origin, headers=headers,
        ) as client,
    ):
        detail = await client.get(linked.headers["location"])
        assert detail.status_code == 200
        assert "Resumed" in detail.text and "Existing note" in detail.text
        with connect(settings.state_db) as connection:
            assert tuple(connection.execute(
                """SELECT id, quantity, captured_price, captured_currency, source_region
                   FROM list_items""",
            ).fetchone()) == ("existing-item", 3, "5.99", "EUR", "eu")
            progress = connection.execute("SELECT completed_quantity FROM list_item_progress")
            assert progress.fetchone()[0] == 2
            assert connection.execute("SELECT completed FROM build_steps").fetchone()[0] == 1
            assert connection.execute("SELECT status FROM list_builds").fetchone()[0] == "paused"
            assert tuple(connection.execute(
                "SELECT name, region FROM lists WHERE id<>'legacy'",
            ).fetchone()) == ("Project parts", "global")
