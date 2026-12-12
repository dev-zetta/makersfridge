from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest
from makersfridge_web import vendor_catalogs
from makersfridge_web.app import create_app
from makersfridge_web.config import DesktopAccess
from makersfridge_web.security import token_hash
from test_catalog import make_settings

from makersfridge.models import Product, utc_now
from makersfridge.storage import Catalog
from makersfridge.vendor_packs import REGISTRY_NAME, build_vendor_packs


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
    for product_id, vendor_id, name in (
        ("btt-board", "bigtreetech", "Workshop controller"),
        ("biqu-board", "biqu", "Printer expansion board"),
    ):
        source.write_product(Product(
            id=product_id, name=name, supplier_id=vendor_id,
            first_seen=timestamp, last_seen=timestamp,
        ))
    output = tmp_path / "packs"
    registry = build_vendor_packs(
        source, output, repository="dev-zetta/makersfridge-catalogs", tag="catalog-test",
    )
    requests: list[str] = []
    offline = False

    def download(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if offline:
            raise httpx.ConnectError("Offline", request=request)
        return httpx.Response(200, stream=FixtureStream(output / request.url.path.split("/")[-1]))

    monkeypatch.setattr(
        vendor_catalogs, "PublicNetworkTransport", lambda: httpx.MockTransport(download),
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
        assert status["installed"] == []

        chosen = [("csrf", csrf), *(("vendor_ids", vendor.id) for vendor in registry.vendors)]
        install = await client.post(
            "/settings/catalogs/install", content=urlencode(chosen),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert install.status_code == 202
        installed = (await client.get("/settings/catalogs/status")).json()
        assert len(installed["installed"]) == 2
        assert not installed["jobs"]
        assert "Workshop controller" in (await client.get("/")).text

        offline = True
        refresh = await client.post("/settings/catalogs/refresh", data={"csrf": csrf})
        assert refresh.status_code == 202
        cached = (await client.get("/settings/catalogs/status")).json()
        assert cached["registry_error"]
        assert cached["available"] == status["available"]
        hidden = await client.post("/settings/catalogs/visibility", data={
            "vendor_id": "bigtreetech", "csrf": csrf, "hidden": "true",
        })
        assert hidden.json() == {"hidden": True}
        assert "Workshop controller" not in (await client.get("/")).text
        assert "Workshop controller" in (await client.get("/products/btt-board")).text
        assert any(path.endswith(REGISTRY_NAME) for path in requests)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(hosted)), base_url="http://test",
    ) as client:
        assert (await client.get("/settings/catalogs")).status_code == 404
