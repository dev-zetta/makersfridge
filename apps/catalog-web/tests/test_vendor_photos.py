from io import BytesIO
from pathlib import Path

import httpx
import pytest
from makersfridge_web import vendor_photos as photos
from PIL import Image

SOURCE = "https://store.bblcdn.com/product/photo.png"


def test_vendor_photo_caches_resized_webp_by_full_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    picture = BytesIO()
    with Image.new("RGB", (900, 450), "green") as image:
        image.save(picture, format="PNG")
    requests: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        assert {"authorization", "cookie", "referer"}.isdisjoint(request.headers)
        if request.url.path == "/product/photo.png":
            return httpx.Response(302, headers={
                "location": str(request.url.copy_with(path="/cdn/photo.png")),
                "set-cookie": "vendor-tracking-id=example; Path=/; Secure",
            })
        return httpx.Response(
            200, stream=httpx.ByteStream(picture.getvalue()), headers={"content-type": "image/png"},
        )

    monkeypatch.setattr(photos, "PublicNetworkTransport", lambda: httpx.MockTransport(serve))
    first_url = f"{SOURCE}?version=1"
    second_url = f"{SOURCE}?version=2"
    first = photos.vendor_photo(tmp_path, first_url)
    second = photos.vendor_photo(tmp_path, second_url)
    assert first is not None and second is not None and first != second
    assert first.is_relative_to(tmp_path / "vendor-photo-cache")
    assert requests == [
        first_url, first_url.replace("/product/", "/cdn/"),
        second_url, second_url.replace("/product/", "/cdn/"),
    ]
    with Image.open(first) as thumbnail:
        assert thumbnail.format == "WEBP"
        assert 0 < thumbnail.width <= 640
        assert thumbnail.width == thumbnail.height * 2

    def offline() -> httpx.BaseTransport:
        pytest.fail("A cached photo should not require a connection")

    monkeypatch.setattr(photos, "PublicNetworkTransport", offline)
    assert photos.vendor_photo(tmp_path, first_url) == first
    assert photos.vendor_photo(tmp_path, second_url) == second


@pytest.mark.parametrize("url", [
    "http://store.bblcdn.com/product.png",
    "https://user@store.bblcdn.com/product.png",
    "https://store.bblcdn.com:8443/product.png",
    "https://store.bblcdn.com.example.com/product.png",
    "https://www.meanwellaustralia.com.au.example.org/product.jpg",
    "https://127.0.0.1/product.png",
])
def test_vendor_photo_source_requires_reviewed_https_origin(url: str) -> None:
    assert photos.photo_source_allowed(SOURCE)
    assert photos.photo_source_allowed(
        "https://www.meanwellaustralia.com.au/sites/default/files/styles/product_thumbnail/"
        "public/2024-09/MEAN%20WELL%20LRS-150.jpg?itok=CPaarGuc"
    )
    assert not photos.photo_source_allowed(url)


def test_vendor_photo_does_not_follow_unreviewed_redirects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if str(request.url) != SOURCE:
            pytest.fail("An unreviewed destination must never be reached")
        return httpx.Response(302, headers={"location": "https://example.com/image.png"})

    monkeypatch.setattr(photos, "PublicNetworkTransport", lambda: httpx.MockTransport(serve))
    assert photos.vendor_photo(tmp_path, SOURCE) is None
    assert requests == [SOURCE]
    assert not list(tmp_path.rglob("*.webp"))


def test_vendor_photo_rejects_non_raster_content_and_oversized_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = b"<svg xmlns='http://www.w3.org/2000/svg'><rect width='1' height='1'/></svg>"

    def serve(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, stream=httpx.ByteStream(data), headers={"content-type": "image/png"},
        )

    monkeypatch.setattr(photos, "PublicNetworkTransport", lambda: httpx.MockTransport(serve))
    assert photos.vendor_photo(tmp_path, SOURCE) is None

    stream = BytesIO()
    with Image.new("RGB", (8, 8), "blue") as image:
        image.save(stream, format="PNG")
    data = stream.getvalue()
    monkeypatch.setattr(photos, "MAX_PHOTO_BYTES", len(data) - 1)
    assert photos.vendor_photo(tmp_path, f"{SOURCE}?version=oversized") is None
    assert not list(tmp_path.rglob("*.webp"))
