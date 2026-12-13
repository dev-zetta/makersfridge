from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO, cast
from uuid import uuid4

import httpx
from pydantic import TypeAdapter

from makersfridge.http import DestinationDeniedError, PublicNetworkTransport
from makersfridge.models import Product, utc_now
from makersfridge.vendor_packs import (
    DEFAULT_REPOSITORY,
    NUMBERED_REGISTRY_NAME,
    REGISTRY_NAME,
    NumberedVendorRegistry,
    PackFile,
    Vendor,
    VendorRegistry,
    extract_vendor_assets,
    read_vendor_metadata,
)
from makersfridge_web.state import connect

CATALOG_REPOSITORY = DEFAULT_REPOSITORY
REGISTRY_URL = f"https://github.com/{CATALOG_REPOSITORY}/releases/latest/download/{REGISTRY_NAME}"
NUMBERED_REGISTRY_URL = (
    f"https://github.com/{CATALOG_REPOSITORY}/releases/latest/download/{NUMBERED_REGISTRY_NAME}"
)
MAX_REGISTRY_BYTES = 2 * 1024**2
REGISTRY_TIMEOUT = 20
PACK_TIMEOUT = 2 * 60 * 60
RELEASE_PATH = re.compile(
    rf"/{re.escape(CATALOG_REPOSITORY)}/releases/download/[A-Za-z0-9][A-Za-z0-9._-]*/"
    rf"(?:{re.escape(REGISTRY_NAME)}|{re.escape(NUMBERED_REGISTRY_NAME)}"
    r"|makersfridge-vendor-[a-z0-9-]+\.zip)"
)
ASSET_HOSTS = frozenset({"release-assets.githubusercontent.com", "objects.githubusercontent.com"})
CatalogRegistry = VendorRegistry | NumberedVendorRegistry
REGISTRY_ADAPTER: TypeAdapter[CatalogRegistry] = TypeAdapter(CatalogRegistry)


class VendorCatalogError(ValueError):
    """An official catalog operation failed with a message suitable for the user."""


class NumberedRegistryMissing(VendorCatalogError):
    """The latest catalog release uses the original registry format."""


@dataclass(frozen=True)
class InstalledVendor:
    id: str
    name: str
    version: str
    product_count: int
    hidden: bool
    offline: bool


def setup_complete(state_path: Path) -> bool:
    with connect(state_path) as connection:
        return bool(connection.execute(
            "SELECT setup_complete FROM vendor_catalog_settings WHERE singleton=1"
        ).fetchone()[0])


def complete_setup(state_path: Path) -> None:
    with connect(state_path) as connection, connection:
        connection.execute("UPDATE vendor_catalog_settings SET setup_complete=1 WHERE singleton=1")


def installed_vendors(state_path: Path) -> list[InstalledVendor]:
    with connect(state_path) as connection:
        rows = connection.execute(
            """SELECT id, name, version, product_count, offline, vendor_id IS NOT NULL AS hidden
               FROM vendor_catalogs LEFT JOIN hidden_vendor_catalogs ON vendor_id=id
               ORDER BY name COLLATE NOCASE, id"""
        )
        return [InstalledVendor(
            id=row["id"], name=row["name"], version=row["version"],
            product_count=row["product_count"], hidden=bool(row["hidden"]),
            offline=bool(row["offline"]),
        ) for row in rows]


def hidden_vendors(state_path: Path) -> tuple[str, ...]:
    with connect(state_path) as connection:
        return tuple(row[0] for row in connection.execute(
            "SELECT vendor_id FROM hidden_vendor_catalogs ORDER BY vendor_id"
        ))


def set_vendor_hidden(state_path: Path, vendor_id: str, hidden: bool) -> None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,127}", vendor_id):
        raise VendorCatalogError("Invalid vendor ID.")
    with connect(state_path) as connection, connection:
        if hidden:
            connection.execute(
                "INSERT OR IGNORE INTO hidden_vendor_catalogs(vendor_id) VALUES (?)", (vendor_id,),
            )
        else:
            connection.execute("DELETE FROM hidden_vendor_catalogs WHERE vendor_id=?", (vendor_id,))


def vendor_revision(connection: sqlite3.Connection) -> str | None:
    return cast(str | None, connection.execute(
        "SELECT revision FROM vendor_catalog_settings WHERE singleton=1"
    ).fetchone()[0])


def vendor_products(connection: sqlite3.Connection) -> Iterator[Product]:
    rows = connection.execute(
        "SELECT product_json FROM vendor_catalog_products ORDER BY product_id"
    )
    for row in rows:
        yield Product.model_validate_json(row[0])


def vendor_product_ids(state_path: Path) -> frozenset[str]:
    with connect(state_path) as connection:
        return frozenset(row[0] for row in connection.execute(
            "SELECT product_id FROM vendor_catalog_products"
        ))


def is_vendor_product(state_path: Path, product_id: str) -> bool:
    with connect(state_path) as connection:
        return connection.execute(
            "SELECT 1 FROM vendor_catalog_products WHERE product_id=?", (product_id,),
        ).fetchone() is not None


def _release_url(url: httpx.URL) -> bool:
    return (
        url.scheme == "https" and url.host == "github.com" and url.port is None
        and not url.userinfo and not url.query and not url.fragment
        and bool(RELEASE_PATH.fullmatch(url.raw_path.decode("ascii")))
    )


def _allowed_download(url: httpx.URL) -> bool:
    return str(url) in {REGISTRY_URL, NUMBERED_REGISTRY_URL} or _release_url(url) or (
        url.scheme == "https" and url.host in ASSET_HOSTS and url.port is None
        and not url.userinfo and not url.fragment
        and url.path.startswith(("/github-production-release-asset/",
                                 "/github-production-release-asset-2e65be/"))
    )


@contextmanager
def _official_response(url: str, deadline: float) -> Iterator[httpx.Response]:
    try:
        with httpx.Client(
            follow_redirects=False, trust_env=False, timeout=httpx.Timeout(8.0),
            transport=PublicNetworkTransport(), headers={"Accept-Encoding": "identity"},
        ) as client:
            request = client.build_request("GET", url)
            for _ in range(5):
                if not _allowed_download(request.url):
                    raise VendorCatalogError("The catalog download used an unexpected address.")
                if monotonic() >= deadline:
                    raise VendorCatalogError("The catalog download timed out. Try again.")
                with closing(client.send(request, stream=True)) as response:
                    if response.next_request is not None:
                        request = response.next_request
                        continue
                    if response.status_code == 404 and url == NUMBERED_REGISTRY_URL:
                        raise NumberedRegistryMissing("The numbered catalog index is unavailable.")
                    if response.status_code != 200:
                        raise VendorCatalogError(
                            f"The official catalog download failed (HTTP {response.status_code})."
                        )
                    yield response
                    return
            raise VendorCatalogError("The official catalog redirected too many times.")
    except httpx.TimeoutException as error:
        raise VendorCatalogError("The catalog download timed out. Try again.") from error
    except (httpx.HTTPError, httpx.InvalidURL, DestinationDeniedError) as error:
        raise VendorCatalogError("Could not connect to the official catalog. Try again.") from error


def _transfer(
    url: str, target: BinaryIO, *, limit: int, timeout: int, pack: PackFile | None = None,
) -> None:
    deadline = monotonic() + timeout
    digest = sha256()
    received = 0
    with _official_response(url, deadline) as response:
        if response.headers.get("content-encoding", "").lower() not in ("", "identity"):
            raise VendorCatalogError("The catalog download used an unsupported encoding.")
        length = response.headers.get("content-length")
        if length is not None and (
            not re.fullmatch(r"[0-9]{1,16}", length) or int(length) > limit
            or (pack is not None and int(length) != pack.size)
        ):
            raise VendorCatalogError("The catalog download has an unexpected size.")
        for chunk in response.iter_raw():
            received += len(chunk)
            if received > limit:
                raise VendorCatalogError("The catalog download exceeded its expected size.")
            if monotonic() >= deadline:
                raise VendorCatalogError("The catalog download timed out. Try again.")
            digest.update(chunk)
            target.write(chunk)
    if pack is not None and (received != pack.size or digest.hexdigest() != pack.sha256):
        raise VendorCatalogError("The catalog download failed its checksum. Try again.")


def _validated_registry(raw: str | bytes) -> CatalogRegistry:
    try:
        registry = REGISTRY_ADAPTER.validate_json(raw)
        for vendor in registry.vendors:
            if any(
                not _release_url(httpx.URL(str(pack.url)))
                for pack in (vendor.metadata, *vendor.assets)
            ):
                raise ValueError("unexpected catalog pack descriptor")
    except (ValueError, httpx.InvalidURL) as error:
        raise VendorCatalogError("The official catalog index is invalid.") from error
    return registry


def cached_registry(state_path: Path) -> CatalogRegistry | None:
    with connect(state_path) as connection:
        row = connection.execute(
            "SELECT registry_json FROM vendor_catalog_settings WHERE singleton=1"
        ).fetchone()
    return _validated_registry(row[0]) if row[0] is not None else None


def refresh_registry(state_path: Path) -> CatalogRegistry:
    with BytesIO() as data:
        try:
            _transfer(
                NUMBERED_REGISTRY_URL, data, limit=MAX_REGISTRY_BYTES, timeout=REGISTRY_TIMEOUT,
            )
        except NumberedRegistryMissing:
            _transfer(REGISTRY_URL, data, limit=MAX_REGISTRY_BYTES, timeout=REGISTRY_TIMEOUT)
        raw = data.getvalue()
    registry = _validated_registry(raw)
    with connect(state_path) as connection, connection:
        connection.execute(
            "UPDATE vendor_catalog_settings SET registry_json=? WHERE singleton=1", (raw,),
        )
    return registry


def _download_pack(pack: PackFile, archive: Path) -> None:
    with archive.open("wb") as stream:
        _transfer(str(pack.url), stream, limit=pack.size, timeout=PACK_TIMEOUT, pack=pack)


def _installed(connection: sqlite3.Connection, vendor_id: str) -> sqlite3.Row | None:
    return cast(sqlite3.Row | None, connection.execute(
        "SELECT version, offline FROM vendor_catalogs WHERE id=?", (vendor_id,),
    ).fetchone())


def _validate_bundled_ids(base_path: Path, vendor: Vendor, products: list[Product]) -> None:
    incoming = {product.id for product in products}
    try:
        with closing(sqlite3.connect(f"{base_path.resolve().as_uri()}?mode=ro", uri=True)) as base:
            columns = {row[1] for row in base.execute("PRAGMA table_info(products)")}
            if "supplier_id" in columns:
                foreign_ids = base.execute(
                    "SELECT id FROM products WHERE supplier_id<>?", (vendor.id,),
                )
            elif vendor.id == "bambu-lab":
                return
            else:
                foreign_ids = base.execute("SELECT id FROM products")
            if incoming.intersection(row[0] for row in foreign_ids):
                raise VendorCatalogError("A catalog product conflicts with a bundled vendor.")
    except sqlite3.Error as error:
        raise VendorCatalogError("The bundled catalog could not be checked.") from error


def _bump_revision(connection: sqlite3.Connection) -> None:
    connection.execute(
        "UPDATE vendor_catalog_settings SET revision=? WHERE singleton=1", (uuid4().hex,),
    )


def _save_products(connection: sqlite3.Connection, vendor: Vendor, products: list[Product]) -> None:
    known = {row["product_id"]: row for row in connection.execute(
        "SELECT product_id, product_json, retired FROM vendor_catalog_products WHERE vendor_id=?",
        (vendor.id,),
    )}
    incoming = {product.id for product in products}
    for product in products:
        if product.supplier_id != vendor.id or product.id.startswith("local-catalog-"):
            raise VendorCatalogError("The catalog contains a product with an invalid vendor or ID.")
        update = connection.execute(
            """INSERT INTO vendor_catalog_products(product_id, vendor_id, product_json, retired)
               VALUES (?, ?, ?, 0) ON CONFLICT(product_id) DO UPDATE
               SET product_json=excluded.product_json, retired=0
               WHERE vendor_id=excluded.vendor_id""",
            (product.id, vendor.id, product.model_dump_json()),
        )
        if update.rowcount != 1:
            raise VendorCatalogError("The catalog contains a product owned by another vendor.")
    for product_id in known.keys() - incoming:
        row = known[product_id]
        if not row["retired"]:
            product = Product.model_validate_json(row["product_json"])
            retired = product.model_copy(update={
                "active": False, "removed_at": product.removed_at or utc_now(),
            })
            connection.execute(
                "UPDATE vendor_catalog_products SET product_json=?, retired=1 WHERE product_id=?",
                (retired.model_dump_json(), product_id),
            )


def install_vendor(
    state_path: Path, vendor: Vendor, *, offline: bool = False, base_path: Path | None = None,
) -> None:
    if offline and not vendor.assets:
        raise VendorCatalogError("No offline files are available for this catalog.")
    with connect(state_path) as connection:
        initial = _installed(connection, vendor.id)
    initial_version = initial["version"] if initial else None
    if initial is not None and initial_version == vendor.version and (
        not offline or initial["offline"]
    ):
        return

    root = state_path.parent
    products = None
    try:
        with TemporaryDirectory(prefix=".vendor-download-", dir=root) as work:
            archive = Path(work) / "pack.zip"
            if initial_version != vendor.version:
                _download_pack(vendor.metadata, archive)
                products = read_vendor_metadata(archive, vendor, root)
                if base_path is not None:
                    _validate_bundled_ids(base_path, vendor, products)
            if offline:
                for pack in vendor.assets:
                    _download_pack(pack, archive)
                    extract_vendor_assets(archive, vendor, root)
    except VendorCatalogError:
        raise
    except (ValueError, OSError) as error:
        raise VendorCatalogError("The catalog files could not be verified and saved.") from error

    with connect(state_path) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        current = _installed(connection, vendor.id)
        version = current["version"] if current else None
        if version not in (initial_version, vendor.version):
            raise VendorCatalogError("This catalog changed while downloading. Try again.")
        if version == vendor.version:
            if offline and current is not None and not current["offline"]:
                connection.execute("UPDATE vendor_catalogs SET offline=1 WHERE id=?", (vendor.id,))
                _bump_revision(connection)
            return
        if products is None:
            raise VendorCatalogError("This catalog changed while downloading. Try again.")
        connection.execute(
            """INSERT INTO vendor_catalogs(id, name, version, product_count, offline)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,
               version=excluded.version, product_count=excluded.product_count,
               offline=excluded.offline""",
            (vendor.id, vendor.name, vendor.version, vendor.product_count, offline),
        )
        _save_products(connection, vendor, products)
        _bump_revision(connection)
