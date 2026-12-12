import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest
from makersfridge_web.app import create_app
from makersfridge_web.config import DesktopAccess
from makersfridge_web.custom_catalogs import PRODUCT_ID_PREFIX
from makersfridge_web.state import connect
from pydantic import HttpUrl
from test_auth import create_user, submit_login
from test_catalog import make_catalog, make_settings
from test_model_library import STL
from test_projects import csrf, logged_in

from makersfridge.catalog_bundle import pack_catalog
from makersfridge.models import Asset, AssetKind, CategoryAssignment, Product, Provenance
from makersfridge.storage import Catalog

DATE = datetime(2026, 12, 12, tzinfo=UTC)
DIGEST = sha256(STL).hexdigest()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def catalog_zip(root: Path, *, updated: bool = False) -> bytes:
    catalog = Catalog(root)
    mount = Product(
        id="private-fixture-mount", name="Field mount" if not updated else "Updated field mount",
        first_seen=DATE, last_seen=DATE,
        category_assignments=[CategoryAssignment(
            id="fixture-hardware", label="Fixture hardware",
            provenance=Provenance(kind="manual_override", reference="Test record"),
        )],
    )
    catalog.write_product(mount)
    if not updated:
        blob = catalog.blob_path(DIGEST, ".stl")
        blob.parent.mkdir(parents=True)
        blob.write_bytes(STL)
        catalog.write_product(Product(
            id="private-fixture-plate", name="Field plate",
            supplier_id="fixture-supplier", manufacturer="Fixture shop",
            first_seen=DATE, last_seen=DATE, assets=[Asset(
                id="plate-mesh", kind=AssetKind.MODEL, source_url=HttpUrl("https://example.org/part"),
                original_filename="plate.stl", media_type="model/stl",
                blob_path=blob.relative_to(root).as_posix(), sha256=DIGEST,
                size=len(STL), retrieved_at=DATE,
            )],
        ))
    output = root / "workshop.zip"
    pack_catalog(catalog, output, catalog_id="workshop-parts", name="Workshop parts")
    return output.read_bytes()


@pytest.mark.anyio
async def test_custom_catalog_search_private_list_export_and_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_settings(tmp_path)
    original_catalog = sha256(settings.catalog_db.read_bytes()).digest()
    create_user(settings, "member", admin=False)
    content = catalog_zip(tmp_path / "first")
    async with (
        logged_in(settings) as owner,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(settings)), base_url="http://test",
        ) as member,
    ):
        assert (await member.get("/custom-catalogs")).status_code == 303
        assert (await submit_login(member, username="member")).status_code == 303
        token = csrf(settings)
        upload = await owner.post(
            "/custom-catalogs/upload", data={"csrf": token},
            files={"file": ("workshop.zip", content, "application/zip")},
        )
        assert upload.status_code == 303, upload.text
        assert "Workshop parts" in (await owner.get(upload.headers["location"])).text
        assert "Workshop parts" not in (await member.get("/custom-catalogs")).text

        mixed = (await owner.get("/api/products")).json()
        assert {"Field mount", "Field plate", "Power Distribution Board"} <= {
            entry["name"] for entry in mixed["items"]
        }
        category = await owner.get("/api/products?category=fixture-hardware&q=field")
        assert category.json()["total"] == 1
        mount = category.json()["items"][0]
        assert mount["id"].startswith(PRODUCT_ID_PREFIX)
        plate = (await owner.get("/api/products?q=field+plate")).json()["items"][0]
        product_url = f"/products/{plate['id']}"
        asset_url = f"/assets/{plate['id']}/plate-mesh"
        assert len((await member.get("/api/products?q=field")).json()["items"]) == 0
        assert (await member.get(product_url)).status_code == 404
        assert (await member.get(asset_url)).status_code == 404
        assert "Field plate" in (await owner.get(product_url)).text
        download = await owner.get(asset_url, headers={"Range": "bytes=0-8"})
        assert download.status_code == 206 and download.content == STL[:9]
        assert download.headers["cache-control"] == "private, no-store"

        selection = await owner.post("/selection/add", data={
            "csrf": token, "product_ids": [mount["id"], plate["id"]], "quantity": "2",
            "list_id": "__new__", "list_name": "Imported hardware", "region": "us",
        })
        assert selection.status_code == 303, selection.text
        list_url = selection.headers["location"].partition("?")[0]
        page = await owner.get(list_url)
        assert "Field plate" in page.text and "Field mount" in page.text
        assert (await member.get(list_url)).status_code == 404
        share = await owner.post(list_url + "/share", data={
            "csrf": token, "username": "member", "role": "viewer",
        })
        assert share.status_code == 409
        shared = await owner.post("/lists", data={
            "csrf": token, "name": "Shared list", "region": "us",
        })
        shared_url = shared.headers["location"]
        assert (await owner.post(shared_url + "/share", data={
            "csrf": token, "username": "member", "role": "viewer",
        })).status_code == 303
        assert (await owner.post(shared_url + "/items", data={
            "csrf": token, "product_id": plate["id"],
        })).status_code == 409

        project = await owner.get(list_url + "/export?format=zip")
        assert project.status_code == 200
        with ZipFile(BytesIO(project.content)) as archive:
            asset = next(name for name in archive.namelist() if name.endswith("/plate.stl"))
            assert archive.read(asset) == STL

        updated = catalog_zip(tmp_path / "second", updated=True)
        monkeypatch.setattr(
            "makersfridge_web.custom_catalog_routes.download_catalog_bundle",
            lambda url: BytesIO(updated),
        )
        imported = await owner.post("/custom-catalogs/url", data={
            "csrf": token, "url": "https://example.org/catalog.zip",
        })
        assert imported.status_code == 303, imported.text
        updated_mount = (await owner.get("/api/products?q=updated+field")).json()["items"][0]
        assert updated_mount["id"] == mount["id"]
        assert (await owner.get("/api/products?q=field+plate")).json()["total"] == 0
        assert (await owner.get("/api/products?q=field+plate&lifecycle=inactive")).json()[
            "items"
        ][0]["id"] == plate["id"]
        assert (await owner.get(asset_url)).content == STL

    assert sha256(settings.catalog_db.read_bytes()).digest() == original_catalog
    backup = tmp_path / "state-backup.sqlite"
    with connect(settings.state_db) as source, closing(sqlite3.connect(backup)) as target:
        source.backup(target)
    restored_settings = replace(
        settings, catalog_db=make_catalog(tmp_path / "catalog-update"), state_db=backup,
    )
    async with logged_in(restored_settings) as restored:
        page = await restored.get(list_url)
        assert "Updated field mount" in page.text and "Field plate" in page.text
        assert (await restored.get(asset_url)).content == STL


@pytest.mark.anyio
async def test_desktop_custom_catalog_uses_existing_profile_and_origin(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    access = DesktopAccess(7777, "desktop-credential")
    desktop = replace(settings, desktop_access=access)
    app = create_app(desktop)
    content = catalog_zip(tmp_path / "fixture")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=access.origin,
            headers={"Authorization": f"Bearer {access.token}"},
        ) as client,
    ):
        page = await client.get("/custom-catalogs")
        assert page.status_code == 200
        token = page.text.split('name="csrf" value="', 1)[1].split('"', 1)[0]
        files = {"file": ("desktop.zip", content, "application/zip")}
        rejected = await client.post("/custom-catalogs/upload", data={"csrf": token}, files=files)
        assert rejected.status_code == 403
        accepted = await client.post(
            "/custom-catalogs/upload", data={"csrf": token}, files=files,
            headers={"Origin": access.origin},
        )
        assert accepted.status_code == 303, accepted.text
        assert (await client.get("/api/products?q=field")).json()["total"] == 2
