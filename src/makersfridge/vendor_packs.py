"""Versioned vendor packs use canonical product records and content-addressed assets."""

from __future__ import annotations

import re
import stat
from collections import defaultdict
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO, Annotated, Literal
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo
from zlib import error as ZlibError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from makersfridge.catalog_bundle import (
    MAX_MANIFEST_BYTES,
    MAX_PRODUCT_BYTES,
    PRODUCT_PATH,
    ZIP_END,
    _check_commerce,
    _check_text,
    _read_entry,
    _validate_raster,
)
from makersfridge.models import Asset, AssetKind, Product, RightsStatus, Sha256, StableId
from makersfridge.release import PACK_LIMIT
from makersfridge.storage import Catalog, atomic_write, canonical_json
from makersfridge.suppliers import SUPPLIERS
from makersfridge.validation import sha256_file, validate_product

DEFAULT_REPOSITORY = "dev-zetta/makersfridge-catalogs"
REGISTRY_NAME = "vendor-registry.json"
NUMBERED_REGISTRY_NAME = "vendor-registry-v2.json"
MANIFEST_NAME = "manifest.json"
NOTICE_NAME = "NOTICE.txt"
ASSET_PREFIX = "vendor-assets/"
METADATA_LIMIT = 64 * 1024**2
METADATA_EXPANDED_LIMIT = 128 * 1024**2
PREVIEW_LIMIT = 192 * 1024
MAX_ENTRIES = 8_000
MAX_DIRECTORY_BYTES = 2 * 1024**2
MAX_NOTICE_BYTES = 2 * 1024**2
PRODUCT_PREFIX = "local-catalog-"
ASSET_PATH = re.compile(r"vendor-assets/([0-9a-f]{2})/([0-9a-f]{64})(\.[a-z0-9]{2,5})")
ALLOWED_MEDIA = {
    ".png": (AssetKind.IMAGE, "image/png"),
    ".jpg": (AssetKind.IMAGE, "image/jpeg"),
    ".jpeg": (AssetKind.IMAGE, "image/jpeg"),
    ".gif": (AssetKind.IMAGE, "image/gif"),
    ".webp": (AssetKind.IMAGE, "image/webp"),
    ".step": (AssetKind.MODEL, "model/step"),
    ".stp": (AssetKind.MODEL, "model/step"),
    ".stl": (AssetKind.MODEL, "model/stl"),
    ".3mf": (AssetKind.MODEL, "model/3mf"),
    ".zip": (AssetKind.ARCHIVE, "application/zip"),
    ".pdf": (AssetKind.DOCUMENT, "application/pdf"),
    ".txt": (AssetKind.DOCUMENT, "text/plain"),
    ".md": (AssetKind.DOCUMENT, "text/plain"),
}
PREVIEW_FORMATS = {
    ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".gif": "GIF", ".webp": "WEBP",
}
VendorName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
CatalogVersion = Annotated[int, Field(gt=0, le=2**53 - 1)]


class PackFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    url: Annotated[str, StringConstraints(min_length=12, max_length=2_048)]
    size: int = Field(gt=0, le=PACK_LIMIT)
    sha256: Sha256

    @field_validator("url")
    @classmethod
    def https_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if (
            parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.fragment or any(char.isspace() or ord(char) < 32 for char in value)
        ):
            raise ValueError("Vendor pack URLs must use HTTPS")
        return value


class Vendor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: StableId
    name: VendorName
    version: Sha256
    product_count: int = Field(gt=0, lt=MAX_ENTRIES)
    metadata: PackFile
    assets: list[PackFile] = Field(default_factory=list, max_length=32)

    @field_validator("name")
    @classmethod
    def printable(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("Vendor name must contain printable characters")
        return value

    @field_validator("metadata")
    @classmethod
    def metadata_size(cls, value: PackFile) -> PackFile:
        if value.size > METADATA_LIMIT:
            raise ValueError("Vendor metadata ZIP exceeds 64 MiB")
        return value

    @field_validator("assets")
    @classmethod
    def unique_archives(cls, values: list[PackFile]) -> list[PackFile]:
        if len({archive.url for archive in values}) != len(values):
            raise ValueError("Vendor contains duplicate asset archives")
        return values


class VendorRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1] = 1
    vendors: list[Vendor] = Field(max_length=512)

    @field_validator("vendors")
    @classmethod
    def unique_vendors(cls, values: list[Vendor]) -> list[Vendor]:
        if len({vendor.id for vendor in values}) != len(values):
            raise ValueError("Vendor registry contains duplicate IDs")
        return values


class CatalogChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: CatalogVersion
    content_id: Sha256
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]


class NumberedVendor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: StableId
    name: VendorName
    version: CatalogVersion
    content_id: Sha256
    product_count: int
    metadata: PackFile
    assets: list[PackFile] = Field(default_factory=list, max_length=32)
    changelog: list[CatalogChange] = Field(min_length=1)
    product_digests: dict[StableId, Sha256] = Field(
        default_factory=dict, max_length=MAX_ENTRIES - 1,
    )

    def legacy(self) -> Vendor:
        return Vendor(
            id=self.id, name=self.name, version=self.content_id, product_count=self.product_count,
            metadata=self.metadata, assets=self.assets,
        )

    @model_validator(mode="after")
    def validate_history(self) -> NumberedVendor:
        self.legacy()
        latest = self.changelog[0]
        if (latest.version, latest.content_id) != (self.version, self.content_id):
            raise ValueError("The latest changelog entry must match the vendor catalog")
        if any(newer.version <= older.version for newer, older in pairwise(self.changelog)):
            raise ValueError("Catalog changelog versions must be unique and newest first")
        if self.product_digests and len(self.product_digests) != self.product_count:
            raise ValueError("Catalog product digests must match the catalog product count")
        return self


class NumberedVendorRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[2] = 2
    vendors: list[NumberedVendor] = Field(max_length=512)

    def legacy(self) -> VendorRegistry:
        return VendorRegistry(vendors=[vendor.legacy() for vendor in self.vendors])

    @field_validator("vendors")
    @classmethod
    def unique_vendors(cls, values: list[NumberedVendor]) -> list[NumberedVendor]:
        if len({vendor.id for vendor in values}) != len(values):
            raise ValueError("Vendor registry contains duplicate IDs")
        return values


class VendorManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1]
    id: StableId
    version: Sha256


def _asset_match(path: str) -> re.Match[str] | None:
    match = ASSET_PATH.fullmatch(path)
    if match is None or match[1] != match[2][:2] or match[3] not in ALLOWED_MEDIA:
        return None
    return match


def _directory_count(path: Path, limit: int) -> int:
    size = path.stat().st_size
    if not ZIP_END.size < size <= limit:
        raise ValueError("Invalid vendor ZIP size")
    with path.open("rb") as stream:
        if stream.read(4) != b"PK\x03\x04":
            raise ValueError("Expected a vendor ZIP")
        stream.seek(-ZIP_END.size, 2)
        magic, disk, directory_disk, disk_count, count, length, offset, comment = ZIP_END.unpack(
            stream.read(ZIP_END.size)
        )
    if (
        magic != b"PK\x05\x06" or disk != 0 or directory_disk != 0 or disk_count != count
        or not 1 <= count <= MAX_ENTRIES or not 0 < length <= MAX_DIRECTORY_BYTES
        or offset + length + ZIP_END.size != size or comment != 0
    ):
        raise ValueError("Invalid vendor ZIP directory")
    return int(count)


def _checked_index(
    archive: ZipFile, count: int, vendor: Vendor, *, metadata: bool,
) -> dict[str, ZipInfo]:
    entries = archive.infolist()
    limit = METADATA_EXPANDED_LIMIT if metadata else PACK_LIMIT
    if len(entries) != count or sum(entry.file_size for entry in entries) > limit:
        raise ValueError("Vendor ZIP exceeds its expanded size limit")
    index: dict[str, ZipInfo] = {}
    for entry in entries:
        name = entry.filename
        if (
            name != entry.orig_filename or name in index
            or not 0 < entry.file_size <= limit or entry.flag_bits & 1
            or entry.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
            or stat.S_IFMT(entry.external_attr >> 16) not in {0, stat.S_IFREG}
            or not (
                name in {MANIFEST_NAME, NOTICE_NAME} or _asset_match(name)
                or (metadata and PRODUCT_PATH.fullmatch(name))
            )
        ):
            raise ValueError(f"Unsupported vendor ZIP entry {entry.orig_filename!r}")
        index[name] = entry
    manifest_entry = index.pop(MANIFEST_NAME, None)
    if manifest_entry is None:
        raise ValueError("Vendor ZIP manifest is missing")
    manifest = VendorManifest.model_validate_json(
        _read_entry(archive, manifest_entry, MAX_MANIFEST_BYTES)
    )
    if (manifest.id, manifest.version) != (vendor.id, vendor.version):
        raise ValueError("Vendor ZIP does not match the catalog selection")
    notice_entry = index.pop(NOTICE_NAME, None)
    if notice_entry is not None:
        _read_entry(archive, notice_entry, MAX_NOTICE_BYTES).decode("utf-8")
    return index


def _copy_verified(
    source: IO[bytes], destination: IO[bytes], expected_size: int, expected_digest: str,
) -> None:
    digest = sha256()
    remaining = expected_size
    while chunk := source.read(min(remaining + 1, 1024 * 1024)):
        if len(chunk) > remaining:
            raise ValueError("Vendor asset exceeded its declared size")
        digest.update(chunk)
        destination.write(chunk)
        remaining -= len(chunk)
    if remaining or digest.hexdigest() != expected_digest:
        raise ValueError("Vendor asset failed size or SHA-256 verification")


def _install_entries(
    archive: ZipFile, entries: list[ZipInfo], root: Path, *, previews: bool = False,
) -> None:
    if not entries:
        return
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".vendor-assets-", dir=root) as work:
        staged = []
        for entry in entries:
            match = _asset_match(entry.filename)
            if match is None:
                raise ValueError("Invalid vendor asset path")
            target = root / entry.filename
            if not target.resolve().is_relative_to(root):
                raise ValueError("Vendor asset path escapes the catalog directory")
            temporary = Path(work) / match[2]
            temporary = temporary.with_suffix(match[3])
            with archive.open(entry) as source, temporary.open("wb") as destination:
                _copy_verified(source, destination, entry.file_size, match[2])
            if previews:
                _validate_raster(temporary.read_bytes(), PREVIEW_FORMATS[match[3]])
            staged.append((temporary, target, match[2]))
        for temporary, target, digest in staged:
            if target.is_file() and sha256_file(target) == digest:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary.replace(target)


def _product_records(
    archive: ZipFile, index: dict[str, ZipInfo], vendor: Vendor,
) -> tuple[list[Product], dict[str, Asset]]:
    products = []
    assets: dict[str, Asset] = {}
    records = sorted(name for name in index if PRODUCT_PATH.fullmatch(name))
    if len(records) != vendor.product_count:
        raise ValueError("Vendor product count does not match the registry")
    for name in records:
        record = Product.model_validate_json(
            _read_entry(archive, index.pop(name), MAX_PRODUCT_BYTES)
        )
        if (
            record.supplier_id != vendor.id or record.id.startswith(PRODUCT_PREFIX)
            or name != f"products/{record.id}.json" or not record.name.strip()
        ):
            raise ValueError(f"Vendor product does not match its catalog: {name}")
        record.description_html = ""
        _check_text(record.model_dump())
        _check_commerce(record)
        issues = validate_product(record, Catalog(Path(".")), check_blobs=False)
        if issues:
            raise ValueError(f"{record.id}: {issues[0].message}")
        for asset in record.assets:
            if asset.blob_path is None:
                continue
            match = _asset_match(asset.blob_path)
            if (
                match is None or match[2] != asset.sha256
                or (asset.kind, asset.media_type) != ALLOWED_MEDIA[match[3]]
                or not asset.size or not _has_license(asset)
                or (asset.blob_path in assets and assets[asset.blob_path].size != asset.size)
            ):
                raise ValueError(f"Invalid vendor asset metadata for {asset.id}")
            assets[asset.blob_path] = asset
        products.append(record)
    return products, assets


def read_vendor_metadata(archive: Path, vendor: Vendor, asset_root: Path) -> list[Product]:
    """Validate the pack after download and install its optional small previews."""
    try:
        count = _directory_count(archive, METADATA_LIMIT)
        with ZipFile(archive) as source:
            index = _checked_index(source, count, vendor, metadata=True)
            products, assets = _product_records(source, index, vendor)
            for name, entry in index.items():
                if (
                    name not in assets or assets[name].size != entry.file_size
                    or Path(name).suffix not in PREVIEW_FORMATS or entry.file_size > PREVIEW_LIMIT
                ):
                    raise ValueError(f"Invalid preview entry {name!r}")
            _install_entries(source, list(index.values()), asset_root, previews=True)
            return products
    except (BadZipFile, EOFError, ZlibError) as error:
        raise ValueError("Invalid vendor metadata ZIP") from error


def extract_vendor_assets(archive: Path, vendor: Vendor, asset_root: Path) -> None:
    """Install an optional archive whose bytes were verified against the registry."""
    try:
        count = _directory_count(archive, PACK_LIMIT)
        with ZipFile(archive) as source:
            index = _checked_index(source, count, vendor, metadata=False)
            if not index:
                raise ValueError("Vendor asset ZIP contains no assets")
            _install_entries(source, list(index.values()), asset_root)
    except (BadZipFile, EOFError, ZlibError) as error:
        raise ValueError("Invalid vendor asset ZIP") from error


def _has_license(asset: Asset) -> bool:
    return asset.license_url is not None and asset.rights_status in {
        RightsStatus.PERMISSIVE, RightsStatus.LICENSED,
    }


def _prepare_product(catalog: Catalog, record: Product) -> tuple[Product, dict[str, Path]]:
    blobs: dict[str, Path] = {}
    for asset in record.assets:
        if not asset.blob_path:
            continue
        suffix = Path(asset.blob_path).suffix.casefold()
        if (
            not _has_license(asset) or asset.rejection_reason
            or suffix not in ALLOWED_MEDIA or ALLOWED_MEDIA[suffix][0] != asset.kind
        ):
            asset.blob_path = asset.sha256 = asset.size = asset.retrieved_at = None
            continue
        source = (catalog.root / asset.blob_path).resolve()
        if (
            not source.is_relative_to(catalog.root.resolve()) or not source.is_file()
            or asset.size != source.stat().st_size or not asset.sha256
        ):
            raise ValueError(f"Licensed vendor asset is missing or incomplete: {asset.blob_path}")
        asset.blob_path = f"{ASSET_PREFIX}{asset.sha256[:2]}/{asset.sha256}{suffix}"
        asset.media_type = ALLOWED_MEDIA[suffix][1]
        blobs[asset.blob_path] = source
    # A local rendition may keep its source image processing record only while the original
    # asset retains its matching digest.
    for asset in record.assets:
        if asset.image_processing:
            parent = record.asset(asset.parent_asset_id) if asset.parent_asset_id else None
            if parent is None or parent.sha256 != asset.image_processing.source_sha256:
                asset.image_processing = None
    record.description_html = ""
    return record, blobs


def _notice(products: list[Product], sources: dict[str, Path]) -> bytes:
    lines = ["Maker's Fridge vendor assets", "", "Source files retain their original terms."]
    listed = set()
    licenses = set()
    for product in products:
        for asset in product.assets:
            if not asset.blob_path or asset.blob_path in listed:
                continue
            listed.add(asset.blob_path)
            lines.extend([
                "", f"{product.name} / {asset.original_filename}", f"Path: {asset.blob_path}",
                f"Source: {asset.source_url}", f"License: {asset.license_url}",
            ])
            if asset.original_filename.upper().startswith(("LICENSE", "COPYING", "NOTICE")) or (
                asset.source_path and Path(asset.source_path).name.upper().startswith(
                    ("LICENSE", "COPYING", "NOTICE")
                )
            ):
                licenses.add(asset.blob_path)
    for relative in sorted(licenses):
        path = sources[relative]
        if path.stat().st_size <= 256 * 1024:
            lines.extend(["", f"Terms from {relative}", path.read_text(encoding="utf-8")])
    notice = ("\n".join(lines) + "\n").encode()
    if len(notice) > MAX_NOTICE_BYTES:
        raise ValueError("Vendor asset attribution exceeds the notice size limit")
    return notice


def _archives(paths: dict[str, Path], overhead: int, limit: int) -> list[dict[str, Path]]:
    archives: list[dict[str, Path]] = []
    size = limit
    for name, path in sorted(paths.items()):
        cost = path.stat().st_size + 76 + 2 * len(name)
        if cost + overhead > limit:
            raise ValueError(f"Vendor asset is too large for an offline pack: {name}")
        if not archives or size + cost > limit or len(archives[-1]) >= MAX_ENTRIES - 2:
            archives.append({})
            size = overhead
        archives[-1][name] = path
        size += cost
    return archives


def _write_archive(
    path: Path, records: dict[str, bytes], blobs: dict[str, Path], *, limit: int,
) -> None:
    with ZipFile(path, "w", allowZip64=False) as archive:
        for name, content in sorted(records.items()):
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, content)
        for name, blob in sorted(blobs.items()):
            match = _asset_match(name)
            if match is None:
                raise ValueError(f"Invalid source asset path: {name}")
            info = ZipInfo(name)
            info.file_size = blob.stat().st_size
            with blob.open("rb") as source, archive.open(info, "w") as destination:
                _copy_verified(source, destination, info.file_size, match[2])
    _directory_count(path, limit)


def _pack_file(path: Path, base_url: str) -> PackFile:
    return PackFile(
        url=f"{base_url}/{path.name}", size=path.stat().st_size, sha256=sha256_file(path),
    )


def _product_quantity(count: int) -> str:
    noun = "product" if count == 1 else "products"
    return f"{count} {noun}"


def _record_version(
    vendor: Vendor, product_digests: dict[str, str], previous: NumberedVendor | None,
) -> NumberedVendor:
    if previous is None:
        version = 1
        summary = f"First numbered release with {_product_quantity(vendor.product_count)}."
        history = []
    else:
        version = previous.version + 1
        history = previous.changelog
        if not previous.product_digests:
            summary = f"Updated the catalog to {_product_quantity(vendor.product_count)}."
        else:
            old = previous.product_digests
            added = len(product_digests.keys() - old.keys())
            updated = sum(old[key] != product_digests[key] for key in old.keys() & product_digests)
            removed = len(old.keys() - product_digests.keys())
            summary = " ".join(
                f"{label} {_product_quantity(count)}."
                for label, count in (("Added", added), ("Updated", updated), ("Removed", removed))
                if count
            ) or "Updated catalog assets or attribution."
    change = CatalogChange(version=version, content_id=vendor.version, summary=summary)
    return NumberedVendor(
        id=vendor.id, name=vendor.name, version=version, content_id=vendor.version,
        product_count=vendor.product_count, metadata=vendor.metadata, assets=vendor.assets,
        changelog=[change, *history],
        product_digests=product_digests,
    )


def _build_vendor(
    catalog: Catalog, output: Path, base_url: str, vendor_id: str, products: list[Product],
    max_pack_bytes: int, previous: NumberedVendor | None,
) -> NumberedVendor:
    records = {}
    product_digests = {}
    blobs: dict[str, Path] = {}
    previews: set[str] = set()
    for product in sorted(products, key=lambda record: record.id):
        record, asset_sources = _prepare_product(catalog, product)
        name = f"products/{record.id}.json"
        if name in records or record.id.startswith(PRODUCT_PREFIX):
            raise ValueError(f"Invalid or duplicate official product ID: {record.id}")
        issues = validate_product(record, catalog, check_blobs=False)
        if issues:
            raise ValueError(f"{record.id}: {issues[0].message}")
        _check_text(record.model_dump())
        _check_commerce(record)
        encoded = canonical_json(record).encode()
        if len(encoded) > MAX_PRODUCT_BYTES:
            raise ValueError(f"Vendor product metadata is too large: {record.id}")
        records[name] = encoded
        product_digests[record.id] = sha256(encoded).hexdigest()
        blobs.update(asset_sources)
        candidates = sorted(
            asset.blob_path for asset in record.assets
            if asset.blob_path and asset.size and asset.size <= PREVIEW_LIMIT
            and Path(asset.blob_path).suffix in PREVIEW_FORMATS
        )
        if candidates:
            previews.add(candidates[0])
    notice = _notice(products, blobs) if blobs else b""
    digest = sha256(notice)
    for name, content in records.items():
        digest.update(name.encode())
        digest.update(b"\0")
        digest.update(content)
    content_id = digest.hexdigest()
    if previous is not None and previous.content_id == content_id:
        if previous.product_count != len(records):
            raise ValueError(f"Previous registry product count does not match {vendor_id}")
        return previous.model_copy(update={"product_digests": product_digests})
    manifest = VendorManifest(schema_version=1, id=vendor_id, version=content_id)
    manifest_bytes = manifest.model_dump_json().encode()
    common = {MANIFEST_NAME: manifest_bytes}
    if notice:
        common[NOTICE_NAME] = notice
    metadata = output / f"makersfridge-vendor-{vendor_id}-{content_id}-metadata.zip"
    preview_files = {name: blobs[name] for name in sorted(previews)}
    if sum(map(len, records.values())) + sum(
        path.stat().st_size for path in preview_files.values()
    ) + sum(map(len, common.values())) > METADATA_EXPANDED_LIMIT:
        raise ValueError(f"Vendor catalog expands beyond its metadata limit: {vendor_id}")
    _write_archive(metadata, {**common, **records}, preview_files, limit=METADATA_LIMIT)
    offline = {name: source for name, source in blobs.items() if name not in previews}
    overhead = 22 + sum(len(data) + 128 + 2 * len(name) for name, data in common.items())
    assets = []
    for number, group in enumerate(_archives(offline, overhead, max_pack_bytes), start=1):
        path = output / f"makersfridge-vendor-{vendor_id}-{content_id}-assets-{number:03}.zip"
        _write_archive(path, common, group, limit=max_pack_bytes)
        assets.append(_pack_file(path, base_url))
    vendor = Vendor(
        id=vendor_id, name=SUPPLIERS.get(vendor_id, products[0].manufacturer), version=content_id,
        product_count=len(records), metadata=_pack_file(metadata, base_url), assets=assets,
    )
    return _record_version(vendor, product_digests, previous)


def build_vendor_packs(
    catalog: Catalog, output: Path, *, repository: str, tag: str,
    supplier_ids: list[str] | None = None, max_pack_bytes: int = PACK_LIMIT,
    previous_registry: VendorRegistry | NumberedVendorRegistry | None = None,
) -> VendorRegistry:
    """Write new packs and both registries, reusing unchanged published pack references."""
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Expected a GitHub owner/repository")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", tag):
        raise ValueError("Expected a GitHub release tag usable as a URL component")
    if not 0 < max_pack_bytes <= PACK_LIMIT:
        raise ValueError(f"Vendor asset packs must be at most {PACK_LIMIT} bytes")
    vendors: dict[str, list[Product]] = defaultdict(list)
    for record in catalog.products():
        vendors[record.supplier_id].append(record)
    requested = set(supplier_ids or vendors)
    unknown = requested.difference(vendors)
    if not requested or unknown:
        raise ValueError(f"No matching catalog products: {', '.join(sorted(unknown))}")
    base_url = f"https://github.com/{repository}/releases/download/{tag}"
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError(f"vendor pack output must be empty: {output}")
    previous = {}
    if isinstance(previous_registry, VendorRegistry):
        previous = {
            vendor.id: _record_version(vendor, {}, None) for vendor in previous_registry.vendors
        }
    elif previous_registry is not None:
        previous = {vendor.id: vendor for vendor in previous_registry.vendors}
    with TemporaryDirectory(prefix=".build-vendors-", dir=output) as work:
        staging = Path(work)
        for vendor_id in sorted(requested):
            previous[vendor_id] = _build_vendor(
                catalog, staging, base_url, vendor_id, vendors[vendor_id], max_pack_bytes,
                previous.get(vendor_id),
            )
        numbered = NumberedVendorRegistry(vendors=[previous[key] for key in sorted(previous)])
        registry = numbered.legacy()
        atomic_write(staging / REGISTRY_NAME, registry.model_dump_json(indent=2) + "\n")
        atomic_write(staging / NUMBERED_REGISTRY_NAME, numbered.model_dump_json(indent=2) + "\n")
        registry_files = {REGISTRY_NAME, NUMBERED_REGISTRY_NAME}
        for item in sorted(staging.iterdir(), key=lambda path: path.name in registry_files):
            item.replace(output / item.name)
    return registry
