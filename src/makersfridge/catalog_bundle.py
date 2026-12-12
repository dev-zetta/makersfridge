from __future__ import annotations

import re
import stat
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from struct import Struct
from typing import Annotated, BinaryIO, Literal
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo
from zlib import error as ZlibError

from PIL import Image
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

from makersfridge.model_files import (
    MAX_MODEL_BYTES,
    MAX_MODEL_PACKAGE_MEMBERS,
    MODEL_FORMATS,
    validate_model_file,
)
from makersfridge.models import Asset, AssetKind, Product, RegionalOffer, StableId, Variant
from makersfridge.storage import Catalog, canonical_json
from makersfridge.validation import validate_product

MAX_CATALOG_BUNDLE_BYTES = 64 * 1024**2
MAX_EXPANDED_BYTES = 128 * 1024**2
MAX_PRODUCTS = 1_000
MAX_ENTRIES = 3_000
MAX_MANIFEST_BYTES = 4 * 1024
MAX_PRODUCT_BYTES = 512 * 1024
MAX_DIRECTORY_BYTES = 2 * 1024**2
MAX_IMAGE_PIXELS = 16_000_000
ZIP_END = Struct("<4s4H2LH")
MANIFEST_PATH = "manifest.json"
PRODUCT_PATH = re.compile(r"products/([a-z0-9][a-z0-9-]{2,127})\.json")
BLOB_PATH = re.compile(r"blobs/sha256/([0-9a-f]{2})/([0-9a-f]{64})(\.[a-z0-9]{2,5})")
PRICE = re.compile(r"[0-9]{1,13}(?:\.[0-9]{1,8})?")
MAX_PRICE = Decimal("1000000000000")
UNSAFE_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")
IMAGE_FORMATS = {
    ".gif": ("GIF", "image/gif"),
    ".jpeg": ("JPEG", "image/jpeg"),
    ".jpg": ("JPEG", "image/jpeg"),
    ".png": ("PNG", "image/png"),
    ".webp": ("WEBP", "image/webp"),
}
MODEL_XML_SUFFIXES = {".model", ".xml", ".rels", ".config", ".json", ".txt"}


class BundleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1]
    id: StableId
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]

    @field_validator("name")
    @classmethod
    def printable(cls, name: str) -> str:
        if not name.isprintable():
            raise ValueError("Catalog name must contain printable characters")
        return name


@dataclass(frozen=True)
class CatalogBundle:
    id: str
    name: str
    products: list[Product]
    blobs: dict[str, bytes]


def _directory_count(stream: BinaryIO, *, entry_limit: int = MAX_ENTRIES) -> int:
    size = stream.seek(0, 2)
    if size > MAX_CATALOG_BUNDLE_BYTES:
        raise ValueError("Catalog ZIPs can be up to 64 MiB")
    stream.seek(0)
    if size < ZIP_END.size or stream.read(4) != b"PK\x03\x04":
        raise ValueError("Choose a versioned catalog ZIP")
    # Check bounds before ZipFile builds its in-memory central directory index.
    stream.seek(-ZIP_END.size, 2)
    magic, disk, directory_disk, disk_count, count, length, offset, comment = ZIP_END.unpack(
        stream.read(ZIP_END.size)
    )
    if (
        magic != b"PK\x05\x06"
        or disk != 0
        or directory_disk != 0
        or disk_count != count
        or not 1 <= count <= entry_limit
        or not 0 < length <= MAX_DIRECTORY_BYTES
        or offset + length + ZIP_END.size != size
        or comment != 0
    ):
        raise ValueError("Invalid catalog ZIP directory")
    return int(count)


def _index_archive(archive: ZipFile, count: int) -> dict[str, ZipInfo]:
    members = archive.infolist()
    if len(members) != count or sum(member.file_size for member in members) > MAX_EXPANDED_BYTES:
        raise ValueError("Catalog ZIP has too many files or exceeds 128 MiB when expanded")
    index: dict[str, ZipInfo] = {}
    for member in members:
        name = member.filename
        if (
            name != member.orig_filename
            or stat.S_IFMT(member.external_attr >> 16) not in {0, stat.S_IFREG}
            or member.flag_bits & 1
            or member.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
            or not (
                name == MANIFEST_PATH or PRODUCT_PATH.fullmatch(name) or BLOB_PATH.fullmatch(name)
            )
        ):
            raise ValueError(f"Unsupported catalog ZIP entry {member.orig_filename!r}")
        if name in index:
            raise ValueError(f"Duplicate catalog ZIP entry {name!r}")
        index[name] = member
    return index


def _read_entry(archive: ZipFile, entry: ZipInfo, limit: int) -> bytes:
    if not 0 < entry.file_size <= limit:
        raise ValueError(f"Invalid size for catalog ZIP entry {entry.filename!r}")
    with archive.open(entry) as source:
        content = source.read(limit + 1)
    if len(content) != entry.file_size:
        raise ValueError(f"Incorrect size for catalog ZIP entry {entry.filename!r}")
    return content


def _check_text(value: object) -> None:
    if isinstance(value, str) and UNSAFE_TEXT.search(value):
        raise ValueError("Catalog metadata contains invalid control characters")
    if isinstance(value, dict):
        for key, child in value.items():
            _check_text(key)
            _check_text(child)
    if isinstance(value, list):
        for child in value:
            _check_text(child)


def _check_commerce(product: Product) -> None:
    offers: list[RegionalOffer | Variant] = [*product.offers, *product.variants]
    for offer in offers:
        for price in (offer.price, offer.compare_at_price):
            if price is not None and (not PRICE.fullmatch(price) or Decimal(price) > MAX_PRICE):
                raise ValueError(f"{product.id}: price must be an unsigned finite decimal")
        if offer.currency is not None and not re.fullmatch(r"[A-Z]{3}", offer.currency):
            raise ValueError(f"{product.id}: currency must be a three-letter code")


def _parse_products(archive: ZipFile, index: dict[str, ZipInfo]) -> list[Product]:
    records = sorted((name, entry) for name, entry in index.items() if name.startswith("products/"))
    if not 1 <= len(records) <= MAX_PRODUCTS:
        raise ValueError("A catalog ZIP must contain 1–1,000 products")
    products = []
    for path, entry in records:
        product = Product.model_validate_json(_read_entry(archive, entry, MAX_PRODUCT_BYTES))
        if path != f"products/{product.id}.json":
            raise ValueError(f"Product ID does not match the ZIP path {path!r}")
        if not product.name.strip() or not product.name.isprintable():
            raise ValueError(f"Product {product.id} requires a printable name")
        # Retain only plain text and structured description blocks from external catalogs.
        product.description_html = ""
        _check_text(product.model_dump())
        _check_commerce(product)
        products.append(product)
    return products


def _referenced_blobs(products: list[Product]) -> dict[str, list[Asset]]:
    references: dict[str, list[Asset]] = {}
    product_ids = {product.id for product in products}
    catalog = Catalog(Path("."))
    for product in products:
        # Reuse the canonical metadata and relation checks without touching the filesystem.
        issues = validate_product(product, catalog, check_blobs=False)
        if issues:
            raise ValueError(f"{product.id}: {issues[0].message}")
        if any(
            item.linked_product_id and item.linked_product_id not in product_ids
            for item in product.box_contents
        ):
            raise ValueError(f"{product.id}: a box item references a product outside the bundle")
        for asset in product.assets:
            if asset.blob_path is None:
                continue
            match = BLOB_PATH.fullmatch(asset.blob_path)
            if (
                match is None
                or match[1] != match[2][:2]
                or match[2] != asset.sha256
                or asset.size is None
                or not 0 < asset.size <= MAX_MODEL_BYTES
            ):
                raise ValueError(f"{product.id}: invalid blob metadata for {asset.id}")
            references.setdefault(asset.blob_path, []).append(asset)
    return references


def _validate_raster(content: bytes, image_format: str) -> None:
    try:
        with Image.open(BytesIO(content), formats=(image_format,)) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise ValueError("Catalog raster image exceeds 16 million pixels")
            image.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError(f"Invalid {image_format} catalog image") from error


def _check_model_parts(content: bytes, budget: int) -> int:
    stream = BytesIO(content)
    count = _directory_count(stream, entry_limit=MAX_MODEL_PACKAGE_MEMBERS)
    with ZipFile(stream) as archive:
        members = archive.infolist()
        expanded_size = sum(member.file_size for member in members)
        if len(members) != count or expanded_size > budget:
            raise ValueError("Catalog 3MF packages exceed the aggregate expanded size limit")
        # Check format, member paths and XML headers before reading the textures.
        validate_model_file("catalog-model.3mf", content)
        for member in members:
            if member.is_dir() or member.filename == "_rels/.rels":
                continue
            suffix = PurePosixPath(member.filename).suffix.lower()
            if suffix in MODEL_XML_SUFFIXES:
                continue
            if suffix not in IMAGE_FORMATS:
                raise ValueError("3MF catalog models can contain only model and texture files")
            texture = _read_entry(archive, member, MAX_MODEL_BYTES)
            _validate_raster(texture, IMAGE_FORMATS[suffix][0])
    return expanded_size


def _blob_media(path: str, content: bytes, model_budget: int) -> tuple[AssetKind, str, int]:
    suffix = PurePosixPath(path).suffix
    if suffix == ".3mf":
        expanded_size = _check_model_parts(content, model_budget)
        return AssetKind.MODEL, MODEL_FORMATS[suffix][1], expanded_size
    if suffix in MODEL_FORMATS:
        validated = validate_model_file(f"catalog-model{suffix}", content)
        return AssetKind.MODEL, validated.media_type, 0
    if suffix in IMAGE_FORMATS:
        image_format, media_type = IMAGE_FORMATS[suffix]
        _validate_raster(content, image_format)
        return AssetKind.IMAGE, media_type, 0
    raise ValueError("Catalog ZIPs can include STEP, STP, STL, 3MF and raster images")


def _read_blobs(
    archive: ZipFile, index: dict[str, ZipInfo], products: list[Product],
) -> dict[str, bytes]:
    references = _referenced_blobs(products)
    blob_paths = {path for path in index if path.startswith("blobs/")}
    if references.keys() != blob_paths:
        raise ValueError("Catalog ZIP blob entries must match the referenced product assets")
    blobs = {}
    model_budget = MAX_EXPANDED_BYTES
    for path, assets in references.items():
        content = _read_entry(archive, index[path], MAX_MODEL_BYTES)
        digest = sha256(content).hexdigest()
        if any(asset.sha256 != digest or asset.size != len(content) for asset in assets):
            raise ValueError(f"Catalog asset failed size or SHA-256 verification: {path}")
        kind, media_type, expanded_models = _blob_media(path, content, model_budget)
        model_budget -= expanded_models
        for asset in assets:
            if asset.kind != kind:
                raise ValueError(f"Catalog asset kind does not match the uploaded file: {asset.id}")
            suffix = PurePosixPath(asset.original_filename).suffix.lower()
            allowed = MODEL_FORMATS if kind == AssetKind.MODEL else IMAGE_FORMATS
            if suffix not in allowed or (
                kind == AssetKind.MODEL and allowed[suffix][1] != media_type
            ):
                raise ValueError(f"Catalog filename does not match the uploaded file: {asset.id}")
            asset.media_type = media_type
        blobs[path] = content
    return blobs


def read_catalog_bundle(stream: BinaryIO) -> CatalogBundle:
    """Read a validated, bounded catalog ZIP without extracting or fetching anything."""
    try:
        count = _directory_count(stream)
        with ZipFile(stream) as archive:
            index = _index_archive(archive, count)
            if MANIFEST_PATH not in index:
                raise ValueError("Catalog ZIP is missing manifest.json")
            manifest = BundleManifest.model_validate_json(
                _read_entry(archive, index[MANIFEST_PATH], MAX_MANIFEST_BYTES)
            )
            products = _parse_products(archive, index)
            blobs = _read_blobs(archive, index, products)
        return CatalogBundle(manifest.id, manifest.name, products, blobs)
    except (BadZipFile, EOFError, OSError, RuntimeError, UnicodeError, ZlibError) as error:
        raise ValueError("Invalid catalog ZIP") from error


def _write_record(archive: ZipFile, path: str, content: bytes) -> None:
    info = ZipInfo(path)
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    archive.writestr(info, content, compress_type=ZIP_DEFLATED)


def _write_source_records(
    archive: ZipFile, catalog: Catalog, paths: list[Path], expanded_size: int,
) -> None:
    blob_sources: dict[str, Path] = {}
    for path in paths:
        with path.open("rb") as source:
            record = source.read(MAX_PRODUCT_BYTES + 1)
        if len(record) > MAX_PRODUCT_BYTES:
            raise ValueError(f"Product metadata exceeds 512 KiB: {path.name}")
        product = Product.model_validate_json(record)
        if path.name != f"{product.id}.json":
            raise ValueError(f"Product ID does not match the source filename {path.name!r}")
        product.description_html = ""
        for asset in product.assets:
            if not asset.blob_path or not asset.sha256:
                continue
            relative = PurePosixPath(asset.blob_path)
            source_blob = catalog.blob_path(asset.sha256, relative.suffix)
            if source_blob.relative_to(catalog.root).as_posix() != asset.blob_path:
                raise ValueError(f"Invalid source blob path for asset {asset.id}")
            if not source_blob.resolve().is_relative_to(catalog.root) or not source_blob.is_file():
                raise ValueError(f"Missing source blob for asset {asset.id}")
            asset.blob_path = source_blob.relative_to(catalog.root / "data").as_posix()
            blob_sources[asset.blob_path] = source_blob
        content = canonical_json(product).encode()
        expanded_size += len(content)
        if expanded_size > MAX_EXPANDED_BYTES:
            raise ValueError("Catalog ZIP exceeds 128 MiB when expanded")
        _write_record(archive, f"products/{product.id}.json", content)
    if 1 + len(paths) + len(blob_sources) > MAX_ENTRIES:
        raise ValueError("Catalog ZIP has too many files")
    for name, source_blob in sorted(blob_sources.items()):
        with source_blob.open("rb") as source:
            content = source.read(min(MAX_MODEL_BYTES, MAX_EXPANDED_BYTES - expanded_size) + 1)
        expanded_size += len(content)
        if expanded_size > MAX_EXPANDED_BYTES or len(content) > MAX_MODEL_BYTES:
            raise ValueError("Catalog ZIP exceeds its expanded or per-asset size limit")
        _write_record(archive, name, content)


def pack_catalog(
    catalog: Catalog,
    output: Path,
    *,
    catalog_id: str,
    name: str,
    product_ids: tuple[str, ...] = (),
) -> None:
    """Build a catalog ZIP from canonical product JSON and original archive blobs."""
    catalog = Catalog(catalog.root.resolve())
    paths = sorted(catalog.products_dir.glob("*.json"))
    if product_ids:
        selected = set(product_ids)
        paths = [path for path in paths if path.stem in selected]
        missing = selected.difference(path.stem for path in paths)
        if missing:
            raise ValueError(f"Unknown product IDs: {', '.join(sorted(missing))}")
    if not 1 <= len(paths) <= MAX_PRODUCTS:
        raise ValueError("Select 1–1,000 products for the catalog ZIP")
    if any(not path.resolve().is_relative_to(catalog.root) or not path.is_file() for path in paths):
        raise ValueError("Product JSON files must be inside the catalog root")
    manifest = BundleManifest(schema_version=1, id=catalog_id, name=name).model_dump_json().encode()
    buffer = BytesIO()
    with ZipFile(buffer, "w", allowZip64=False) as archive:
        _write_record(archive, MANIFEST_PATH, manifest)
        _write_source_records(archive, catalog, paths, len(manifest))
    read_catalog_bundle(buffer)
    output.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with output.open("xb") as target:
            created = True
            target.write(buffer.getbuffer())
    except BaseException:
        if created:
            output.unlink()
        raise
