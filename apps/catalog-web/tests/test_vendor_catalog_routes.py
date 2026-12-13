from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest
from makersfridge_web import vendor_catalogs, vendor_photos
from makersfridge_web.app import create_app
from makersfridge_web.config import DesktopAccess
from makersfridge_web.security import token_hash
from PIL import Image
from test_catalog import make_settings

from makersfridge.models import Asset, Product, utc_now
from makersfridge.storage import Catalog
from makersfridge.vendor_packs import (
    NUMBERED_REGISTRY_NAME,
    NumberedVendorRegistry,
    build_vendor_packs,
)


class FixtureStream(httpx.SyncByteStream):
    def __init__(self, path: Path) -> None:
        self.path = path

    def __iter__(self) -> Iterator[bytes]:
        yield self.path.read_bytes()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_desktop_setup_can_install_several_vendors_and_manage_them_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Catalog(tmp_path / "source")
    timestamp = utc_now()
    photo_url = "https://biqu.equipment/cdn/shop/files/controller.png"
    photo_path = "/vendor-photos/btt-board/controller-photo"
    photo = Asset(
        id="controller-photo", kind="image", source_url=photo_url,
        original_filename="controller.png", media_type="image/png",
    )
    for product_id, vendor_id, name in (
        ("btt-board", "bigtreetech", "Workshop controller"),
        ("biqu-board", "biqu", "Printer expansion board"),
    ):
        source.write_product(Product(
            id=product_id, name=name, supplier_id=vendor_id,
            first_seen=timestamp, last_seen=timestamp,
            assets=[photo] if vendor_id == "bigtreetech" else [],
        ))
    output = tmp_path / "packs"
    registry = build_vendor_packs(
        source, output, repository="dev-zetta/makersfridge-catalogs", tag="catalog-test",
    )
    active_registry = output
    requests: list[str] = []
    photo_requests: list[str] = []
    offline = False
    fixture_image = tmp_path / "controller.png"
    Image.new("RGB", (40, 30), "teal").save(fixture_image)

    def download(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if offline:
            raise httpx.ConnectError("Offline", request=request)
        filename = request.url.path.rsplit("/", 1)[-1]
        pack = active_registry / filename
        return httpx.Response(
            200, stream=FixtureStream(pack if pack.is_file() else output / filename),
        )

    monkeypatch.setattr(
        vendor_catalogs, "PublicNetworkTransport", lambda: httpx.MockTransport(download),
    )

    def download_photo(request: httpx.Request) -> httpx.Response:
        photo_requests.append(str(request.url))
        if offline:
            raise httpx.ConnectError("Offline", request=request)
        return httpx.Response(
            200, headers={"Content-Type": "image/png"}, stream=FixtureStream(fixture_image),
        )

    monkeypatch.setattr(
        vendor_photos, "PublicNetworkTransport", lambda: httpx.MockTransport(download_photo),
    )
    desktop = DesktopAccess(port=8000, token="d" * 64)
    hosted = make_settings(tmp_path / "desktop")
    settings = replace(hosted, desktop_access=desktop, desktop_reference_only=True)
    csrf = token_hash("local-csrf", settings.secret_key)
    headers = {"Authorization": f"Bearer {desktop.token}", "Origin": desktop.origin}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(settings)), base_url=desktop.origin,
        headers=headers,
    ) as client:
        first_launch = await client.get("/", follow_redirects=False)
        assert first_launch.status_code == 303
        setup = await client.get(first_launch.headers["location"])
        assert "Choose vendor catalogs" in setup.text
        assert "Skip for now" in setup.text
        assert "vendor-catalogs.js" in setup.text
        assert (await client.get("/settings/catalogs/status")).json()["available"] == []
        assert not requests

        denied = await client.post("/settings/catalogs/refresh", data={"csrf": "wrong"})
        assert denied.status_code == 403
        refresh = await client.post("/settings/catalogs/refresh", data={"csrf": csrf})
        assert refresh.status_code == 202
        status = (await client.get("/settings/catalogs/status")).json()
        assert {vendor["id"] for vendor in status["available"]} == {"bigtreetech", "biqu"}
        assert all(vendor["version"] == 1 for vendor in status["available"])
        assert all(vendor["changelog"][0]["version"] == 1 for vendor in status["available"])
        assert status["installed"] == []

        chosen = [("csrf", csrf), *(("vendor_ids", vendor.id) for vendor in registry.vendors)]
        install = await client.post(
            "/settings/catalogs/install", content=urlencode(chosen),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert install.status_code == 202
        installed = (await client.get("/settings/catalogs/status")).json()
        assert len(installed["installed"]) == 2
        assert all(vendor["version"] == 1 for vendor in installed["installed"])
        assert not installed["jobs"]
        catalog = (await client.get("/")).text
        assert "Workshop controller" in catalog and f'src="{photo_path}"' in catalog
        detail = (await client.get("/products/btt-board")).text
        assert f'src="{photo_path}"' in detail
        unauthorized = await client.get(photo_path, headers={"Authorization": "invalid"})
        assert unauthorized.status_code == 401 and not photo_requests
        response = await client.get(photo_path)
        assert response.status_code == 200 and response.headers["content-type"] == "image/webp"
        assert photo_requests == [photo_url]

        previous = NumberedVendorRegistry.model_validate_json(
            (output / NUMBERED_REGISTRY_NAME).read_bytes(),
        )
        updated_board = source.load_product("btt-board")
        updated_board.description_text = "Updated product information"
        source.write_product(updated_board)
        active_registry = tmp_path / "updated-packs"
        build_vendor_packs(
            source, active_registry, repository="dev-zetta/makersfridge-catalogs",
            tag="catalog-update", supplier_ids=["bigtreetech"], previous_registry=previous,
        )
        refresh = await client.post("/settings/catalogs/refresh", data={"csrf": csrf})
        assert refresh.status_code == 202
        updated_status = (await client.get("/settings/catalogs/status")).json()
        newest = next(x for x in updated_status["available"] if x["id"] == "bigtreetech")
        unchanged = next(x for x in updated_status["installed"] if x["id"] == "bigtreetech")
        assert newest["version"] == 2 and unchanged["version"] == 1
        assert newest["content_id"] != unchanged["content_id"]
        assert [change["version"] for change in newest["changelog"]] == [2, 1]

        offline = True
        assert (await client.get(photo_path)).content == response.content
        assert photo_requests == [photo_url]
        refresh = await client.post("/settings/catalogs/refresh", data={"csrf": csrf})
        assert refresh.status_code == 202
        cached = (await client.get("/settings/catalogs/status")).json()
        assert cached["registry_error"]
        assert cached["available"] == updated_status["available"]
        hidden = await client.post("/settings/catalogs/visibility", data={
            "vendor_id": "bigtreetech", "csrf": csrf, "hidden": "true",
        })
        assert hidden.json() == {"hidden": True}
        assert "Workshop controller" not in (await client.get("/")).text
        assert "Workshop controller" in (await client.get("/products/btt-board")).text
        assert any(path.endswith(NUMBERED_REGISTRY_NAME) for path in requests)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(hosted)), base_url="http://test",
    ) as client:
        assert (await client.get("/settings/catalogs")).status_code == 404
        assert (await client.get(photo_path)).status_code == 404
