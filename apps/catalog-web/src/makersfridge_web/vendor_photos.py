from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic

import httpx
from PIL import Image, ImageOps

from makersfridge.catalog_bundle import MAX_IMAGE_PIXELS
from makersfridge.http import USER_AGENT, PublicNetworkTransport
from makersfridge.storage import atomic_write

PHOTO_HOSTS = frozenset({
    "store.bblcdn.com", "store.bblcdn.eu", "cdn.shopify.com", "biqu.equipment",
    "docs.espressif.com", "www.waveshare.com", "www.meanwellaustralia.com.au",
})
RASTER_TYPES = {
    "image/jpeg": "JPEG", "image/png": "PNG", "image/gif": "GIF", "image/webp": "WEBP",
}
MAX_PHOTO_BYTES = 8 * 1024**2
MAX_THUMBNAIL_BYTES = 1024**2
THUMBNAIL_SIZE = (640, 640)
DOWNLOAD_TIMEOUT = 12.0
PHOTO_DOWNLOADS = BoundedSemaphore(4)


def photo_source_allowed(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        return False
    return (
        parsed.scheme == "https" and parsed.host in PHOTO_HOSTS and parsed.port in (None, 443)
        and not parsed.userinfo and not parsed.fragment
    )


def _read_photo(response: httpx.Response, deadline: float) -> tuple[bytes, str] | None:
    media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    image_format = RASTER_TYPES.get(media_type)
    if image_format is None or response.headers.get("content-encoding", "").lower() not in (
        "", "identity",
    ):
        return None
    length = response.headers.get("content-length")
    if length is not None and not 0 < int(length) <= MAX_PHOTO_BYTES:
        return None
    data = bytearray()
    for chunk in response.iter_raw():
        if monotonic() >= deadline or len(data) + len(chunk) > MAX_PHOTO_BYTES:
            return None
        data.extend(chunk)
    return bytes(data), image_format


def _download(url: str, deadline: float) -> tuple[bytes, str] | None:
    headers = {
        "Accept": ", ".join(RASTER_TYPES), "Accept-Encoding": "identity", "User-Agent": USER_AGENT,
    }
    address = httpx.URL(url)
    with httpx.Client(
        follow_redirects=False, trust_env=False, timeout=httpx.Timeout(4.0),
        transport=PublicNetworkTransport(),
    ) as client:
        for _ in range(4):
            if monotonic() >= deadline or not photo_source_allowed(str(address)):
                return None
            # Build fresh requests so the client's cookie jar is never sent to any source.
            request = httpx.Request("GET", address, headers=headers)
            with closing(client.send(request, stream=True)) as response:
                if response.has_redirect_location:
                    address = address.join(response.headers["location"])
                    continue
                if response.status_code != 200 or monotonic() >= deadline:
                    return None
                return _read_photo(response, deadline)
    return None


def _thumbnail(data: bytes, image_format: str) -> bytes | None:
    with Image.open(BytesIO(data), formats=(image_format,)) as image:
        if image.width * image.height > MAX_IMAGE_PIXELS:
            return None
        oriented = ImageOps.exif_transpose(image)
        preview = oriented.convert("RGBA" if oriented.has_transparency_data else "RGB")
        preview.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
        preview.info.clear()
        with BytesIO() as output:
            preview.save(output, format="WEBP", quality=82)
            return output.getvalue() if output.tell() <= MAX_THUMBNAIL_BYTES else None


def _cached(path: Path) -> bool:
    return (
        not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= MAX_THUMBNAIL_BYTES
    )


def vendor_photo(profile: Path, url: str) -> Path | None:
    """Fetch and cache a browser-sized rendition of a reviewed vendor photo."""
    if not photo_source_allowed(url):
        return None
    directory = profile / "vendor-photo-cache"
    if directory.is_symlink():
        return None
    path = directory / f"{sha256(url.encode()).hexdigest()}.webp"
    try:
        if _cached(path):
            return path
        deadline = monotonic() + DOWNLOAD_TIMEOUT
        if not PHOTO_DOWNLOADS.acquire(timeout=DOWNLOAD_TIMEOUT):
            return None
        try:
            if _cached(path):
                return path
            downloaded = _download(url, deadline)
            if downloaded is None:
                return None
            thumbnail = _thumbnail(*downloaded)
            if thumbnail is None:
                return None
            atomic_write(path, thumbnail)
            return path
        finally:
            PHOTO_DOWNLOADS.release()
    except (httpx.HTTPError, httpx.InvalidURL, Image.DecompressionBombError,
            OSError, SyntaxError, ValueError):
        return None
