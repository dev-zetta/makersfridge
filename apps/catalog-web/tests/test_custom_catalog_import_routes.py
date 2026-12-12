from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
from makersfridge_web import custom_catalog_routes
from makersfridge_web.app import create_app
from starlette.exceptions import HTTPException
from test_catalog import make_settings
from test_projects import csrf, logged_in

from makersfridge.catalog_bundle import pack_catalog
from makersfridge.models import Product, utc_now
from makersfridge.storage import Catalog


class DownloadStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    def __iter__(self) -> Iterator[bytes]:
        return iter(self.chunks)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_url_import_requires_owner_and_csrf_and_downloads_raw_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_settings(tmp_path)
    source = Catalog(tmp_path / "source")
    now = utc_now()
    source.write_product(Product(id="user-part", name="Custom part", first_seen=now, last_seen=now))
    archive = tmp_path / "catalog.zip"
    pack_catalog(source, archive, catalog_id="owner-catalog", name="Owner catalog")
    payload = archive.read_bytes()
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, stream=DownloadStream([payload[:64], payload[64:]]))

    monkeypatch.setattr(
        custom_catalog_routes, "PublicNetworkTransport", lambda: httpx.MockTransport(respond),
    )
    url = "https://example.com/catalog.zip"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(settings)), base_url="http://test",
    ) as anonymous:
        response = await anonymous.post("/custom-catalogs/url", data={"url": url})
        assert response.status_code == 303 and response.headers["location"] == "/login"
    async with logged_in(settings) as owner:
        denied = await owner.post("/custom-catalogs/url", data={"url": url, "csrf": "wrong"})
        assert denied.status_code == 403
        assert requests == []
        imported = await owner.post(
            "/custom-catalogs/url", data={"url": url, "csrf": csrf(settings)},
        )
        assert imported.status_code == 303
        page = await owner.get(imported.headers["location"])
        assert page.status_code == 200 and "Imported Owner catalog." in page.text
        assert "1 product" in page.text
    assert len(requests) == 1
    assert requests[0].method == "GET" and str(requests[0].url) == url
    assert requests[0].headers["accept-encoding"] == "identity"
    assert "authorization" not in requests[0].headers and "cookie" not in requests[0].headers


@pytest.mark.parametrize("url", [
    "http://example.com/catalog.zip",
    "https://user:password@example.com/catalog.zip",
    "https://example.com:8443/catalog.zip",
])
def test_catalog_fetch_rejects_bad_urls_without_egress(url: str) -> None:
    def unexpected(_: httpx.Request) -> httpx.Response:
        pytest.fail("invalid URL reached the network transport")

    with pytest.raises(HTTPException) as error:
        custom_catalog_routes.download_catalog_bundle(
            url, transport=httpx.MockTransport(unexpected),
        )
    assert error.value.status_code == 422


def test_catalog_fetch_never_follows_redirects() -> None:
    requests: list[httpx.URL] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        requests.append(request.url)
        return httpx.Response(302, headers={"location": "https://another.example.com/catalog.zip"})

    url = "https://example.com/catalog.zip"
    with pytest.raises(HTTPException) as error:
        custom_catalog_routes.download_catalog_bundle(url, transport=httpx.MockTransport(redirect))
    assert error.value.status_code == 422
    assert requests == [httpx.URL(url)]


def test_catalog_fetch_enforces_stream_size_without_content_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(custom_catalog_routes, "MAX_CATALOG_BUNDLE_BYTES", 4)
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, stream=DownloadStream([b"abc", b"def"])),
    )
    with pytest.raises(HTTPException) as error:
        custom_catalog_routes.download_catalog_bundle("https://example.com", transport=transport)
    assert error.value.status_code == 413


@pytest.mark.anyio
async def test_catalog_upload_enforces_actual_multipart_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_settings(tmp_path)
    monkeypatch.setattr(custom_catalog_routes, "MAX_UPLOAD_BYTES", 128)

    async def oversized() -> AsyncIterator[bytes]:
        yield b"--catalog\r\n" + b"x" * 128

    async with logged_in(settings) as owner:
        response = await owner.post(
            "/custom-catalogs/upload", content=oversized(),
            headers={"content-type": "multipart/form-data; boundary=catalog"},
        )
    assert response.status_code == 413
    assert 'role="alert"' in response.text
