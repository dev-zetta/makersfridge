"""Download and verify the official Maker's Fridge vendor packs using the standard library."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import secrets
import stat
import struct
import time
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO
from urllib.parse import urljoin, urlsplit

RELEASE_PATH = "/dev-zetta/makersfridge-catalogs/releases"
REGISTRY_URL = f"https://github.com{RELEASE_PATH}/latest/download/vendor-registry.json"
NUMBERED_REGISTRY_URL = f"https://github.com{RELEASE_PATH}/latest/download/vendor-registry-v2.json"
ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
VERSIONED_RELEASE = re.compile(rf"{RELEASE_PATH}/download/[a-zA-Z0-9][a-zA-Z0-9._-]*/[^/]+")
STABLE_ID = r"[a-z0-9][a-z0-9-]{2,127}"
DIGEST = r"[0-9a-f]{64}"
PRODUCT_PATH = re.compile(rf"products/({STABLE_ID})\.json")
ASSET_PATH = re.compile(
    rf"vendor-assets/([0-9a-f]{{2}})/({DIGEST})\.(?:png|jpe?g|gif|webp|step|stp|stl|3mf|zip|pdf|txt|md)"
)
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
DEVICE_IDS = {"con", "prn", "aux", "nul"} | {
    f"{prefix}{digit}" for prefix in ("com", "lpt") for digit in range(1, 10)
}
MIB = 1024**2
MAX_REGISTRY = 2 * MIB
MAX_METADATA = 64 * MIB
MAX_ASSET_PACK = 1_800_000_000
MAX_ENTRIES = 8_000
MAX_DIRECTORY = 2 * MIB
MAX_PRODUCT = 512 * 1024
MAX_PREVIEW = 192 * 1024
END_OF_DIRECTORY = struct.Struct("<4s4H2LH")


class VendorDownloadError(ValueError):
    """The official vendor catalog could not be downloaded or verified."""


class _DownloadNotFound(VendorDownloadError):
    """The requested official release asset is absent."""


@dataclass(frozen=True)
class Pack:
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Vendor:
    id: str
    name: str
    version: int | str
    content_id: str
    product_count: int
    metadata: Pack
    assets: tuple[Pack, ...]
    changelog: tuple[dict[str, Any], ...]

    def cache_summary(self) -> dict[str, Any]:
        # Keep the original receipt format so previously downloaded packs stay reusable.
        return {
            "id": self.id, "name": self.name, "version": self.content_id,
            "product_count": self.product_count, "metadata_bytes": self.metadata.size,
            "asset_bytes": sum(pack.size for pack in self.assets),
        }

    def summary(self) -> dict[str, Any]:
        result = self.cache_summary()
        if isinstance(self.version, int):
            result.update(
                version=self.version, content_id=self.content_id, changelog=list(self.changelog),
            )
        return result


def _official_release_url(value: str) -> bool:
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return (
        parts.scheme == "https" and parts.netloc == "github.com" and not parts.query
        and not parts.fragment and VERSIONED_RELEASE.fullmatch(parts.path) is not None
    )


def _official_target(url: str) -> tuple[str, str]:
    if len(url) > 16_384 or any(char.isspace() or ord(char) < 32 for char in url):
        raise VendorDownloadError("Invalid official download URL")
    try:
        parts = urlsplit(url)
    except ValueError as error:
        raise VendorDownloadError("Invalid official download URL") from error
    if not (
        url in {REGISTRY_URL, NUMBERED_REGISTRY_URL} or _official_release_url(url) or (
            parts.scheme == "https" and parts.netloc in ASSET_HOSTS and not parts.fragment
            and parts.path.startswith("/github-production-release-asset/")
        )
    ):
        raise VendorDownloadError("Official vendor downloads must stay on GitHub release hosts")
    request_path = parts.path + (f"?{parts.query}" if parts.query else "")
    return parts.netloc, request_path


@contextmanager
def _response(url: str) -> Iterator[http.client.HTTPResponse]:
    for _ in range(5):
        host, path = _official_target(url)
        connection = http.client.HTTPSConnection(host, timeout=30)
        try:
            connection.request("GET", path, headers={
                "Accept-Encoding": "identity", "User-Agent": "makersfridge-cad",
            })
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if location is None:
                    raise VendorDownloadError("GitHub returned a redirect with no location")
                url = urljoin(url, location)
                continue
            if response.status == 404:
                raise _DownloadNotFound("GitHub vendor download failed (HTTP 404)")
            if response.status != 200 or response.getheader("Content-Encoding", "identity") not in {
                "identity", "",
            }:
                raise VendorDownloadError(f"GitHub vendor download failed (HTTP {response.status})")
            yield response
            return
        except http.client.HTTPException as error:
            raise VendorDownloadError("Could not read the GitHub vendor download") from error
        finally:
            connection.close()
    raise VendorDownloadError("Too many redirects for the official vendor download")


def _object(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise VendorDownloadError("Invalid vendor catalog JSON") from error
    if not isinstance(value, dict):
        raise VendorDownloadError("Expected a vendor catalog JSON object")
    return value


def _pack(record: Any, filename: str, limit: int) -> Pack:
    if not isinstance(record, dict):
        raise VendorDownloadError("Invalid vendor pack in the registry")
    url, size, digest = record.get("url"), record.get("size"), record.get("sha256")
    if (
        not isinstance(url, str) or not _official_release_url(url) or not url.endswith(filename)
        or type(size) is not int or not 0 < size <= limit
        or not isinstance(digest, str) or not re.fullmatch(DIGEST, digest)
    ):
        raise VendorDownloadError("Invalid filename, size, or digest in the vendor registry")
    _official_target(url)
    return Pack(url, size, digest)


def _read_registry(url: str) -> dict[str, Any]:
    with _response(url) as response:
        raw = response.read(MAX_REGISTRY + 1)
    if len(raw) > MAX_REGISTRY:
        raise VendorDownloadError("The official vendor registry is too large")
    return _object(raw)


def _changelog(changes: Any, version: int, content_id: str) -> tuple[dict[str, Any], ...]:
    if not isinstance(changes, list) or not changes:
        raise VendorDownloadError("The numbered vendor catalog is missing its changelog")
    previous_version = version + 1
    entries = []
    for change in changes:
        if not isinstance(change, dict):
            raise VendorDownloadError("Invalid vendor changelog entry")
        number, summary, digest = (
            change.get("version"), change.get("summary"), change.get("content_id"),
        )
        if (
            type(number) is not int or not 1 <= number < previous_version
            or not isinstance(summary, str) or not summary.strip() or not summary.isprintable()
            or not isinstance(digest, str) or not re.fullmatch(DIGEST, digest)
        ):
            raise VendorDownloadError("Invalid vendor changelog entry")
        entries.append({"version": number, "content_id": digest, "summary": summary})
        previous_version = number
    if entries[0]["version"] != version or entries[0]["content_id"] != content_id:
        raise VendorDownloadError("Vendor changelog is missing the current version")
    return tuple(entries)


def _registry() -> dict[str, Vendor]:
    try:
        registry = _read_registry(NUMBERED_REGISTRY_URL)
        schema = 2
    except _DownloadNotFound:
        registry = _read_registry(REGISTRY_URL)
        schema = 1
    entries = registry.get("vendors")
    if (
        type(registry.get("schema_version")) is not int or registry["schema_version"] != schema
        or not isinstance(entries, list) or len(entries) > 512
    ):
        raise VendorDownloadError("Unsupported official vendor registry")
    vendors = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise VendorDownloadError("Invalid vendor entry in the registry")
        vendor_id, name, version = entry.get("id"), entry.get("name"), entry.get("version")
        count, offline = entry.get("product_count"), entry.get("assets", [])
        content_id = entry.get("content_id") if schema == 2 else version
        if (
            not isinstance(vendor_id, str) or not re.fullmatch(STABLE_ID, vendor_id)
            or vendor_id in vendors or not isinstance(name, str)
            or not 1 <= len(name) <= 120 or not name.isprintable()
            or not isinstance(content_id, str) or not re.fullmatch(DIGEST, content_id)
            or (schema == 2 and (type(version) is not int or version < 1))
            or type(count) is not int or not 0 < count < MAX_ENTRIES
            or not isinstance(offline, list) or len(offline) > 32
        ):
            raise VendorDownloadError("Invalid or duplicate vendor entry in the registry")
        changelog = _changelog(entry.get("changelog"), version, content_id) if schema == 2 else ()
        prefix = f"/makersfridge-vendor-{vendor_id}-{content_id}"
        metadata = _pack(entry.get("metadata"), f"{prefix}-metadata.zip", MAX_METADATA)
        packs = tuple(
            _pack(item, f"{prefix}-assets-{number:03}.zip", MAX_ASSET_PACK)
            for number, item in enumerate(offline, start=1)
        )
        vendors[vendor_id] = Vendor(
            vendor_id, name, version, content_id, count, metadata, packs, changelog,
        )
    return vendors


def list_vendors() -> dict[str, Any]:
    return {"vendors": [vendor.summary() for vendor in _registry().values()]}


def _copy_verified(
    source: BinaryIO, destination: BinaryIO, size: int, digest: str,
    *, deadline: float | None = None,
) -> None:
    checksum = hashlib.sha256()
    remaining = size
    while chunk := source.read(min(remaining + 1, MIB)):
        if len(chunk) > remaining or (deadline is not None and time.monotonic() > deadline):
            raise VendorDownloadError("Vendor download exceeded its size or time limit")
        checksum.update(chunk)
        destination.write(chunk)
        remaining -= len(chunk)
    if remaining or checksum.hexdigest() != digest:
        raise VendorDownloadError("Vendor download failed size or SHA-256 verification")


def _download(pack: Pack, destination: Path) -> None:
    deadline = time.monotonic() + 2 * 60 * 60
    with _response(pack.url) as response, destination.open("wb") as stream:
        _copy_verified(response, stream, pack.size, pack.sha256, deadline=deadline)


def _directory_count(path: Path) -> int:
    size = path.stat().st_size
    if size <= END_OF_DIRECTORY.size:
        raise VendorDownloadError("Invalid vendor ZIP size")
    with path.open("rb") as stream:
        if stream.read(4) != b"PK\x03\x04":
            raise VendorDownloadError("Vendor ZIP header is missing")
        stream.seek(-END_OF_DIRECTORY.size, 2)
        magic, disk, directory_disk, disk_count, count, length, offset, comment = (
            END_OF_DIRECTORY.unpack(stream.read(END_OF_DIRECTORY.size))
        )
    if (
        magic != b"PK\x05\x06" or disk != 0 or directory_disk != 0 or disk_count != count
        or not 1 <= count <= MAX_ENTRIES or not 0 < length <= MAX_DIRECTORY
        or offset + length + END_OF_DIRECTORY.size != size or comment != 0
    ):
        raise VendorDownloadError("Invalid vendor ZIP directory")
    return count


def _zip_index(archive: zipfile.ZipFile, count: int, metadata: bool) -> dict[str, zipfile.ZipInfo]:
    entries = archive.infolist()
    limit = 128 * MIB if metadata else MAX_ASSET_PACK
    if len(entries) != count or sum(entry.file_size for entry in entries) > limit:
        raise VendorDownloadError("Vendor ZIP exceeds its expanded size limit")
    index: dict[str, zipfile.ZipInfo] = {}
    for entry in entries:
        name = entry.filename
        if (
            entry.orig_filename != name or name in index or not 0 < entry.file_size <= limit
            or entry.flag_bits & 1
            or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
            or stat.S_IFMT(entry.external_attr >> 16) not in {0, stat.S_IFREG}
            or not (
                name in {"manifest.json", "NOTICE.txt"} or ASSET_PATH.fullmatch(name)
                or (metadata and PRODUCT_PATH.fullmatch(name))
            )
        ):
            raise VendorDownloadError(f"Unexpected vendor ZIP entry {entry.orig_filename!r}")
        index[name] = entry
    return index


def _read_entry(archive: zipfile.ZipFile, entry: zipfile.ZipInfo, limit: int) -> bytes:
    if entry.file_size > limit:
        raise VendorDownloadError(f"Vendor ZIP entry is too large: {entry.filename}")
    with archive.open(entry) as stream:
        data = stream.read(limit + 1)
    if len(data) != entry.file_size:
        raise VendorDownloadError(f"Vendor ZIP entry has an unexpected size: {entry.filename}")
    return data


def _read_products(
    archive: zipfile.ZipFile, index: dict[str, zipfile.ZipInfo], vendor: Vendor, root: Path,
) -> dict[str, tuple[int, str]]:
    records = sorted(name for name in index if PRODUCT_PATH.fullmatch(name))
    if len(records) != vendor.product_count:
        raise VendorDownloadError("Vendor product count does not match the registry")
    directory = root / "data" / "products"
    directory.mkdir(parents=True)
    references: dict[str, tuple[int, str]] = {}
    for name in records:
        content = _read_entry(archive, index.pop(name), MAX_PRODUCT)
        product = _object(content)
        product_id = name.removeprefix("products/").removesuffix(".json")
        assets = product.get("assets", [])
        if (
            product_id in DEVICE_IDS or product_id.startswith("local-catalog-")
            or product.get("id") != product_id
            or product.get("supplier_id") != vendor.id or not isinstance(product.get("name"), str)
            or not product["name"].strip() or not isinstance(assets, list)
        ):
            raise VendorDownloadError(f"Invalid product record in vendor pack: {name}")
        for asset in assets:
            if not isinstance(asset, dict):
                raise VendorDownloadError(f"Invalid asset record in vendor pack: {name}")
            path, size, digest = asset.get("blob_path"), asset.get("size"), asset.get("sha256")
            if path is None:
                continue
            match = ASSET_PATH.fullmatch(path) if isinstance(path, str) else None
            if (
                match is None or digest != match[2] or match[1] != match[2][:2]
                or type(size) is not int or not 0 < size <= MAX_ASSET_PACK
                or asset.get("rights_status") not in ("licensed", "permissive")
                or not isinstance(asset.get("license_url"), str)
                or (path in references and references[path] != (size, digest))
            ):
                raise VendorDownloadError(f"Invalid asset metadata in vendor pack: {name}")
            references[path] = (size, digest)
        (directory / f"{product_id}.json").write_bytes(content)
    return references


def _extract_pack(
    path: Path, vendor: Vendor, root: Path, references: dict[str, tuple[int, str]] | None = None,
) -> dict[str, tuple[int, str]]:
    metadata = references is None
    try:
        count = _directory_count(path)
        with zipfile.ZipFile(path) as archive:
            index = _zip_index(archive, count, metadata)
            if "manifest.json" not in index:
                raise VendorDownloadError("Vendor ZIP manifest is missing")
            manifest = _object(_read_entry(archive, index.pop("manifest.json"), 4 * 1024))
            if manifest != {"schema_version": 1, "id": vendor.id, "version": vendor.content_id}:
                raise VendorDownloadError("Vendor ZIP does not match the selected catalog")
            if "NOTICE.txt" in index:
                notice = _read_entry(archive, index.pop("NOTICE.txt"), MAX_DIRECTORY)
                target = root / "NOTICE.txt"
                if target.is_file() and target.read_bytes() != notice:
                    raise VendorDownloadError("Vendor packs contain inconsistent license notices")
                target.write_bytes(notice)
            if references is None:
                references = _read_products(archive, index, vendor, root)
            elif not index:
                raise VendorDownloadError("Vendor offline pack contains no files")
            for name, entry in index.items():
                expected = references.get(name)
                target = root / name
                if (
                    expected is None or expected[0] != entry.file_size or target.exists()
                    or (metadata and (
                        target.suffix not in IMAGE_EXTENSIONS or entry.file_size > MAX_PREVIEW
                    ))
                ):
                    raise VendorDownloadError(f"Unexpected catalog asset in vendor ZIP: {name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, target.open("xb") as destination:
                    _copy_verified(source, destination, *expected)
            return references
    except (zipfile.BadZipFile, EOFError, zlib.error) as error:
        raise VendorDownloadError("Invalid vendor ZIP") from error


def _default_cache() -> Path:
    path = os.environ.get("XDG_CACHE_HOME") or os.environ.get("LOCALAPPDATA")
    return (Path(path) if path else Path.home() / ".cache") / "makersfridge" / "catalogs"


def _cache_available(target: Path, receipt: dict[str, Any]) -> bool:
    marker = target / "vendor-receipt.json"
    try:
        if target.is_symlink() or marker.is_symlink() or marker.stat().st_size > MAX_METADATA:
            return False
        record = _object(marker.read_bytes())
        files = record.pop("files", None)
        if record != receipt or not isinstance(files, dict):
            return False
        product_count = 0
        for name, size in files.items():
            product = name.startswith("data/") and PRODUCT_PATH.fullmatch(name[5:])
            if not (product or name == "NOTICE.txt" or ASSET_PATH.fullmatch(name)):
                return False
            file = target / name
            if (
                not file.resolve().is_relative_to(target) or not file.is_file()
                or file.stat().st_size != size
            ):
                return False
            product_count += int(bool(product))
        return product_count == receipt["product_count"]
    except (OSError, RuntimeError, VendorDownloadError):
        return False


def fetch_vendor(vendor_id: str, cache: Path | None, *, assets: bool) -> dict[str, Any]:
    vendor = _registry().get(vendor_id)
    if vendor is None:
        raise VendorDownloadError(
            f"Vendor was not found: {vendor_id}. Run vendors to list catalogs"
        )
    packs = (vendor.metadata, *(vendor.assets if assets else ()))
    receipt = {
        **vendor.cache_summary(), "packs": [pack.sha256 for pack in packs],
        "offline_assets": bool(assets and vendor.assets),
    }
    summary = {**receipt, **vendor.summary()}
    raw_receipt = json.dumps(receipt, sort_keys=True).encode("utf-8")
    cache = (cache if cache is not None else _default_cache()).expanduser().resolve()
    cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(raw_receipt).hexdigest()
    target = cache / key
    for candidate in (target, *sorted(cache.glob(f"{key}-*"))):
        if _cache_available(candidate, receipt):
            return {**summary, "catalog": str(candidate), "cached": True}
    if target.exists() or target.is_symlink():
        # Leave any incomplete generation readable while publishing its replacement.
        target = cache / f"{key}-{secrets.token_hex(6)}"

    with TemporaryDirectory(prefix=".vendor-download-", dir=cache) as work:
        directory = Path(work)
        stage = directory / "catalog"
        stage.mkdir()
        path = directory / "download.zip"
        references = None
        for pack in packs:
            _download(pack, path)
            references = _extract_pack(path, vendor, stage, references)
            path.unlink()
        if receipt["offline_assets"] and references and any(
            not (stage / filename).is_file() for filename in references
        ):
            raise VendorDownloadError("Vendor packs are missing listed offline files")
        files = {
            file.relative_to(stage).as_posix(): file.stat().st_size
            for file in stage.rglob("*") if file.is_file()
        }
        (stage / "vendor-receipt.json").write_text(
            json.dumps({**receipt, "files": files}, sort_keys=True), encoding="utf-8",
        )
        try:
            stage.rename(target)
        except OSError:
            if not _cache_available(target, receipt):
                raise
    return {**summary, "catalog": str(target), "cached": False}
