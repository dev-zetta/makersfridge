import re
import sqlite3
from collections.abc import AsyncIterator
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from makersfridge_web.app import create_app
from makersfridge_web.config import DesktopAccess
from makersfridge_web.model_routes import MAX_UPLOAD_BYTES
from makersfridge_web.state import connect
from test_auth import create_user, submit_login
from test_catalog import make_catalog, make_settings
from test_projects import csrf, logged_in

from makersfridge.model_submission import import_model_submission
from makersfridge.storage import Catalog

STL = b"""solid triangle
facet normal 0 0 1
  outer loop
    vertex 0 0 0
    vertex 1 0 0
    vertex 0 1 0
  endloop
endfacet
endsolid triangle
"""


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_private_model_publication_submission_and_state_restore(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    original_catalog = sha256(settings.catalog_db.read_bytes()).digest()
    create_user(settings, "member", admin=False)
    async with (
        logged_in(settings) as owner,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(settings)), base_url="http://test",
        ) as member,
    ):
        assert (await member.get("/models")).status_code == 303
        assert (await submit_login(member, username="member")).status_code == 303
        owner_csrf = csrf(settings)
        member_csrf = csrf(settings, "member")
        upload = {"file": ("držiak.stl", STL, "model/stl")}
        assert (await owner.post("/models/import", files=upload)).status_code == 403
        bad = await owner.post(
            "/models/import", data={"csrf": owner_csrf},
            files={"file": ("unknown.stl", b"unrelated content", "model/stl")},
        )
        assert bad.status_code == 422
        assert 'role="alert"' in bad.text
        added = await owner.post(
            "/models/import",
            data={"name": "Custom bracket", "description": "<script>sample</script>",
                  "csrf": owner_csrf},
            files=upload,
        )
        assert added.status_code == 303
        url = added.headers["location"]

        page = await owner.get(url)
        assert page.status_code == 200 and "Private model" in page.text
        assert "&lt;script&gt;sample&lt;/script&gt;" in page.text
        assert "Custom bracket" in (await owner.get("/models?q=bracket")).text
        assert "Custom bracket" not in (await owner.get("/models?q=other")).text
        for suffix in ("", "/download", "/submission"):
            assert (await member.get(url + suffix)).status_code == 404
        assert "Custom bracket" not in (await member.get("/models?view=published")).text
        assert (
            await member.post(url + "/visibility", data={"csrf": member_csrf, "published": "true"})
        ).status_code == 404

        assert (
            await owner.post(url + "/visibility", data={"csrf": owner_csrf, "published": "true"})
        ).status_code == 303
        assert "Custom bracket" in (await member.get("/models?view=published&q=bracket")).text
        download = await member.get(url + "/download")
        assert download.status_code == 200
        assert download.content == STL
        assert "dr%C5%BEiak.stl" in download.headers["content-disposition"]
        assert download.headers["cache-control"] == "private, no-store"
        assert (await member.get(url + "/submission")).status_code == 404
        assert (await member.post(url + "/delete", data={"csrf": member_csrf})).status_code == 404
        contribution = await owner.get(url + "/submission")
        assert contribution.status_code == 200
        bundle = tmp_path / "contribution.zip"
        bundle.write_bytes(contribution.content)
        release_catalog = Catalog(tmp_path / "release-source")
        product = import_model_submission(
            release_catalog, bundle, author="Contributor",
            source_url="https://example.org/bracket", license_url="https://example.org/license",
        )
        assert product.id == "custom-" + url.rsplit("/", 1)[1]
        assert product.assets[0].sha256 == sha256(STL).hexdigest()

    assert sha256(settings.catalog_db.read_bytes()).digest() == original_catalog
    backup = tmp_path / "model-backup.sqlite"
    with connect(settings.state_db) as source, sqlite3.connect(backup) as target:
        source.backup(target)
    replacement = make_catalog(tmp_path / "catalog-update")
    upgraded = replace(settings, catalog_db=replacement, state_db=backup)
    async with logged_in(upgraded) as owner:
        assert (await owner.get(url + "/download")).content == STL
        assert "Published on this installation" in (await owner.get(url)).text
        token = csrf(upgraded)
        assert (
            await owner.post(url + "/visibility", data={"csrf": token, "published": "false"})
        ).status_code == 303
        assert "Custom bracket" not in (await owner.get("/models?view=published")).text
        assert (await owner.post(url + "/delete", data={"csrf": token})).status_code == 303
        assert (await owner.get(url + "/download")).status_code == 404


@pytest.mark.anyio
async def test_desktop_skill_code_is_single_use_and_scoped(tmp_path: Path) -> None:
    web = make_settings(tmp_path)
    desktop = DesktopAccess(7777, "desktop-credential")
    settings = replace(web, desktop_access=desktop)
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {desktop.token}", "Origin": desktop.origin}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=desktop.origin,
        ) as client,
    ):
        page = await client.get("/models", headers=headers)
        assert page.status_code == 200
        csrf_value = re.search(r'name="csrf" value="([^"]+)"', page.text)
        assert csrf_value is not None
        form = {"csrf": csrf_value[1]}
        code_page = await client.post("/models/import-code", headers=headers, data=form)
        assert code_page.status_code == 200
        assert desktop.origin in code_page.text
        assert code_page.headers["cache-control"] == "private, no-store"
        match = re.search(r' value="([A-Za-z0-9_-]{43})" autocomplete="off"', code_page.text)
        assert match is not None
        skill_headers = {"Authorization": f"Bearer {match[1]}"}
        assert (await client.get("/models", headers=skill_headers)).status_code == 401
        upload = {"file": ("triangle.stl", STL, "model/stl")}
        assert (
            await client.post("/api/models/import", headers=headers, files=upload)
        ).status_code == 401
        rejected = await client.post(
            "/api/models/import", headers={**skill_headers, "host": "different.invalid"},
            files=upload,
        )
        assert rejected.status_code == 400
        invalid = await client.post(
            "/api/models/import", headers=skill_headers,
            files={"file": ("bad.exe", b"unrelated", "application/octet-stream")},
        )
        assert invalid.status_code == 422
        created = await client.post("/api/models/import", headers=skill_headers, files=upload)
        assert created.status_code == 201
        record = created.json()
        assert record["published"] is False
        assert record["sha256"] == sha256(STL).hexdigest()
        assert created.headers["location"] == record["url"]
        assert (await client.get(record["url"], headers=headers)).status_code == 200
        assert (
            await client.post("/api/models/import", headers=skill_headers, files=upload)
        ).status_code == 401


@pytest.mark.anyio
async def test_upload_limits_declared_and_streamed_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_settings(tmp_path)
    async with logged_in(settings) as client:
        oversized = await client.post(
            "/models/import",
            files={"file": ("test.stl", STL, "model/stl")},
            headers={"content-length": str(MAX_UPLOAD_BYTES + 1)},
        )
        assert oversized.status_code == 413
        monkeypatch.setattr("makersfridge_web.model_routes.MAX_UPLOAD_BYTES", 128)

        async def oversized_stream() -> AsyncIterator[bytes]:
            yield b"--boundary\r\n" + b"x" * 128

        streamed = await client.post(
            "/models/import", content=oversized_stream(),
            headers={"content-type": "multipart/form-data; boundary=boundary"},
        )
        assert streamed.status_code == 413
