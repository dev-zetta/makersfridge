from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import sleep
from typing import TypedDict, cast
from uuid import uuid4

from makersfridge.catalog_bundle import CatalogBundle
from makersfridge.database import SCHEMA, insert_product
from makersfridge.models import Product
from makersfridge_web.security import now
from makersfridge_web.state import connect
from makersfridge_web.vendor_catalogs import vendor_products, vendor_revision

ASSET_MARKER = "custom-catalog/"
VENDOR_ASSET_MARKER = "vendor-assets/"
PRODUCT_ID_PREFIX = "local-catalog-"
MAX_STORAGE_BYTES = 512 * 1024**2
MAX_PRODUCTS = 20_000
CACHE_VERSION = 1
SCHEMA_DIGEST = sha256(SCHEMA.encode()).hexdigest()
WINDOWS_REPLACE_ERRORS = frozenset({5, 32, 33})
CACHE_REPLACE_DELAYS = (0.02, 0.05, 0.1, 0.2)
# Serialize rebuilds for a profile without keeping a lock for every account ever opened.
CACHE_LOCKS = tuple(Lock() for _ in range(32))


class CatalogSummary(TypedDict):
    id: str
    name: str
    product_count: int
    updated_at: str


class CustomCatalogError(ValueError):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


def _product_id(owner_id: str, catalog_id: str, source_id: str) -> str:
    identity = json.dumps((owner_id, catalog_id, source_id), separators=(",", ":"))
    return PRODUCT_ID_PREFIX + sha256(identity.encode()).hexdigest()


def _read_only_uri(path: Path) -> str:
    return path.resolve().as_uri() + "?mode=ro"


def _normalized_products(
    owner_id: str, bundle: CatalogBundle, blob_hashes: dict[str, str],
) -> Iterator[tuple[Product, list[tuple[str, str]]]]:
    product_ids = {
        product.id: _product_id(owner_id, bundle.id, product.id) for product in bundle.products
    }
    if len(product_ids) != len(bundle.products):
        raise CustomCatalogError("Catalog bundle contains duplicate product IDs")
    for product in bundle.products:
        product_id = product_ids[product.id]
        assets = []
        references = []
        for asset in product.assets:
            if asset.blob_path is not None:
                digest = blob_hashes.get(asset.blob_path)
                if (
                    digest is None or digest != asset.sha256
                    or len(bundle.blobs[asset.blob_path]) != asset.size
                ):
                    raise CustomCatalogError("A bundled asset does not match its catalog metadata")
                references.append((asset.id, digest))
                asset = asset.model_copy(update={
                    "blob_path": f"{ASSET_MARKER}{product_id}/{asset.id}",
                })
            assets.append(asset)
        box_contents = [
            item.model_copy(update={"linked_product_id": product_ids.get(item.linked_product_id)})
            if item.linked_product_id else item
            for item in product.box_contents
        ]
        yield product.model_copy(update={
            "id": product_id,
            "description_html": "",
            "box_contents": box_contents,
            "assets": assets,
        }), references


def _retire_missing_products(
    connection: sqlite3.Connection, owner_id: str, missing: set[str],
) -> None:
    for product_id in sorted(missing):
        payload = connection.execute(
            """SELECT product_json FROM custom_catalog_products
               WHERE owner_id = ? AND product_id = ?""",
            (owner_id, product_id),
        ).fetchone()[0]
        product = Product.model_validate_json(payload)
        product = product.model_copy(update={
            "active": False,
            "removed_at": product.removed_at or now(),
            "offers": [offer.model_copy(update={"listed": False}) for offer in product.offers],
        })
        connection.execute(
            """UPDATE custom_catalog_products SET product_json = ?, retired = 1
               WHERE owner_id = ? AND product_id = ?""",
            (product.model_dump_json(exclude_none=True), owner_id, product_id),
        )


def _save_blobs(
    connection: sqlite3.Connection, owner_id: str, blobs: dict[str, bytes]
) -> None:
    connection.execute(
        """DELETE FROM custom_catalog_blobs WHERE owner_id = ?
           AND NOT EXISTS (
               SELECT 1 FROM custom_catalog_assets
               WHERE owner_id = custom_catalog_blobs.owner_id
                 AND sha256 = custom_catalog_blobs.sha256
           )""",
        (owner_id,),
    )
    existing = {
        row[0] for row in connection.execute(
            "SELECT sha256 FROM custom_catalog_blobs WHERE owner_id = ?", (owner_id,)
        )
    }
    pending = [
        (owner_id, digest, content) for digest, content in blobs.items() if digest not in existing
    ]
    metadata = connection.execute(
        """SELECT COALESCE(SUM(length(CAST(product_json AS BLOB))), 0)
           FROM custom_catalog_products WHERE owner_id = ?""",
        (owner_id,),
    ).fetchone()[0]
    existing_bytes = connection.execute(
        "SELECT COALESCE(SUM(length(data)), 0) FROM custom_catalog_blobs WHERE owner_id = ?",
        (owner_id,),
    ).fetchone()[0]
    pending_bytes = sum(len(content) for _, _, content in pending)
    if metadata + existing_bytes + pending_bytes > MAX_STORAGE_BYTES:
        raise CustomCatalogError("Custom catalog storage is limited to 512 MiB per account", 413)
    connection.executemany(
        "INSERT INTO custom_catalog_blobs(owner_id, sha256, data) VALUES (?, ?, ?)", pending
    )


def save_bundle(
    base_path: Path, state_path: Path, owner_id: str, bundle: CatalogBundle
) -> CatalogSummary:
    blob_hashes = {path: sha256(content).hexdigest() for path, content in bundle.blobs.items()}
    normalized = list(_normalized_products(owner_id, bundle, blob_hashes))
    incoming = {product.id for product, _ in normalized}
    referenced = {digest for _, assets in normalized for _, digest in assets}
    blobs = {
        digest: bundle.blobs[path] for path, digest in blob_hashes.items() if digest in referenced
    }
    summary: CatalogSummary = {
        "id": bundle.id, "name": bundle.name, "product_count": len(normalized),
        "updated_at": now().isoformat(),
    }
    try:
        with closing(sqlite3.connect(_read_only_uri(base_path), uri=True)) as base:
            reserved = {
                row[0] for row in base.execute(
                    "SELECT id FROM products WHERE id GLOB ?", (f"{PRODUCT_ID_PREFIX}*",)
                )
            }
        with connect(state_path) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if not connection.execute(
                "SELECT 1 FROM users WHERE id = ? AND active = 1", (owner_id,)
            ).fetchone():
                raise CustomCatalogError("This account cannot import catalogs", 403)
            existing = {
                row["product_id"]: (row["catalog_id"], row["retired"])
                for row in connection.execute(
                    """SELECT product_id, catalog_id, retired FROM custom_catalog_products
                       WHERE owner_id = ?""",
                    (owner_id,),
                )
            }
            retained = incoming | existing.keys()
            if reserved.intersection(retained):
                raise CustomCatalogError("A custom product ID conflicts with the installed catalog")
            if len(retained) > MAX_PRODUCTS:
                raise CustomCatalogError(
                    "The custom catalog limit is 20,000 retained products per account", 413,
                )
            previous = incoming.intersection(existing)
            if any(existing[product_id][0] != bundle.id for product_id in previous):
                raise CustomCatalogError(
                    "A custom product ID conflicts with another imported catalog",
                )
            missing = {
                product_id for product_id, (catalog_id, retired) in existing.items()
                if catalog_id == bundle.id and not retired and product_id not in incoming
            }
            connection.execute(
                """INSERT INTO custom_catalogs(owner_id, id, name, product_count, updated_at)
                   VALUES (:owner_id, :id, :name, :product_count, :updated_at)
                   ON CONFLICT(owner_id, id) DO UPDATE SET name = excluded.name,
                     product_count = excluded.product_count, updated_at = excluded.updated_at""",
                {"owner_id": owner_id, **summary},
            )
            _retire_missing_products(connection, owner_id, missing)
            for product, references in normalized:
                payload = product.model_dump_json(exclude_none=True)
                changed = connection.execute(
                    """INSERT INTO custom_catalog_products
                       (owner_id, catalog_id, product_id, product_json) VALUES (?, ?, ?, ?)
                       ON CONFLICT(owner_id, product_id) DO UPDATE SET
                         product_json = excluded.product_json, retired = 0
                       WHERE retired OR product_json != excluded.product_json""",
                    (owner_id, bundle.id, product.id, payload),
                )
                if not changed.rowcount:
                    continue
                connection.execute(
                    """DELETE FROM custom_catalog_assets WHERE owner_id = ? AND product_id = ?""",
                    (owner_id, product.id),
                )
                connection.executemany(
                    """INSERT INTO custom_catalog_assets(owner_id, product_id, asset_id, sha256)
                       VALUES (?, ?, ?, ?)""",
                    [(owner_id, product.id, asset_id, digest) for asset_id, digest in references],
                )
            _save_blobs(connection, owner_id, blobs)
            connection.execute(
                """INSERT INTO custom_catalog_revisions(owner_id, revision) VALUES (?, ?)
                   ON CONFLICT(owner_id) DO UPDATE SET revision = excluded.revision""",
                (owner_id, uuid4().hex),
            )
    except sqlite3.IntegrityError as error:
        raise CustomCatalogError(
            "The bundle contains conflicting product or asset records",
        ) from error
    except sqlite3.Error as error:
        raise CustomCatalogError("The catalog could not be saved", 503) from error
    return summary


def list_catalogs(state_path: Path, owner_id: str) -> list[CatalogSummary]:
    with connect(state_path) as connection:
        rows = connection.execute(
            """SELECT id, name, product_count, updated_at FROM custom_catalogs
               WHERE owner_id = ? ORDER BY name COLLATE NOCASE, id""",
            (owner_id,),
        )
        return [cast(CatalogSummary, dict(row)) for row in rows]


def read_asset(
    state_path: Path, owner_id: str, product_id: str, asset_id: str, *,
    expected_sha256: str | None = None,
) -> bytes | None:
    with connect(state_path) as connection:
        row = connection.execute(
            """SELECT blobs.data FROM custom_catalog_assets AS asset
               JOIN custom_catalog_blobs AS blobs
                 ON blobs.owner_id = asset.owner_id AND blobs.sha256 = asset.sha256
               WHERE asset.owner_id = ? AND asset.product_id = ? AND asset.asset_id = ?
                 AND (? IS NULL OR asset.sha256 = ?)""",
            (owner_id, product_id, asset_id, expected_sha256, expected_sha256),
        ).fetchone()
    return cast(bytes, row[0]) if row else None


def _revision(connection: sqlite3.Connection, owner_id: str) -> str | None:
    row = connection.execute(
        "SELECT revision FROM custom_catalog_revisions WHERE owner_id = ?", (owner_id,)
    ).fetchone()
    return cast(str, row[0]) if row else None


def _fingerprint(base_path: Path, revisions: tuple[str | None, str | None]) -> str:
    def file_state(path: Path) -> tuple[int, ...]:
        stat = path.stat()
        return (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)

    wal = base_path.with_name(f"{base_path.name}-wal")
    try:
        wal_state = file_state(wal)
    except FileNotFoundError:
        wal_state = ()
    return json.dumps([
        CACHE_VERSION, SCHEMA_DIGEST, str(base_path), file_state(base_path), wal_state, revisions,
    ])


def _cached(cache: Path, fingerprint: str) -> bool:
    try:
        with closing(sqlite3.connect(_read_only_uri(cache), uri=True)) as connection:
            row = connection.execute("SELECT fingerprint FROM custom_catalog_cache").fetchone()
            return bool(row and row[0] == fingerprint)
    except sqlite3.Error:
        return False


def _replace_cache(replacement: Path, cache: Path) -> None:
    # Windows readers may briefly hold the existing SQLite file open during a refresh.
    for delay in CACHE_REPLACE_DELAYS:
        try:
            replacement.replace(cache)
        except OSError as error:
            if (
                getattr(error, "winerror", None) not in WINDOWS_REPLACE_ERRORS
                or not cache.is_file()
            ):
                raise
            sleep(delay)
        else:
            return
    replacement.replace(cache)


def _merge_base(
    connection: sqlite3.Connection, base_path: Path, overrides: list[Product],
) -> None:
    connection.execute("ATTACH DATABASE ? AS base", (_read_only_uri(base_path),))
    connection.execute(
        "CREATE TEMP TABLE vendor_overrides (id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL)"
    )
    connection.executemany(
        "INSERT INTO vendor_overrides VALUES (?, ?)",
        [(product.id, product.supplier_id) for product in overrides],
    )
    base_product_columns = {
        row[1] for row in connection.execute("PRAGMA base.table_info(products)")
    }
    supplier = "original.supplier_id" if "supplier_id" in base_product_columns else "'bambu-lab'"
    conflict = connection.execute(
        f"""SELECT original.id FROM base.products original
            JOIN vendor_overrides override ON override.id=original.id
            WHERE {supplier} != override.supplier_id LIMIT 1""",  # noqa: S608
    ).fetchone()
    if conflict is not None:
        raise CustomCatalogError("A vendor product conflicts with the installed catalog", 503)
    # Copy in schema order and match by name, allowing older releases to use current defaults.
    tables = connection.execute(
        """SELECT name FROM main.sqlite_schema WHERE type = 'table'
           AND name NOT GLOB 'product_search_*' ORDER BY rowid"""
    ).fetchall()
    for (table,) in tables:
        columns = {row[1] for row in connection.execute(f"PRAGMA base.table_info({table})")}
        if not columns:
            continue
        shared = ", ".join(
            row[1] for row in connection.execute(f"PRAGMA main.table_info({table})")
            if row[1] in columns
        )
        key = "id" if table == "products" else "product_id"
        condition = (
            f"WHERE {key} NOT IN (SELECT id FROM vendor_overrides)" if key in columns else ""
        )
        connection.execute(
            f"INSERT INTO main.{table} ({shared}) SELECT {shared} FROM base.{table} "
            f"{condition} ORDER BY rowid"
        )
    # Keep old references resolvable even if a vendor's first published pack omits them.
    connection.execute(
        """UPDATE products SET active=0
           WHERE supplier_id IN (SELECT supplier_id FROM vendor_overrides)"""
    )


def _vendor_product(
    connection: sqlite3.Connection, product: Product, profile: Path,
) -> Product:
    identities = {
        (asset.id, str(asset.source_url), asset.original_filename) for asset in product.assets
    }
    legacy = {
        asset_id: (digest, size, path)
        for asset_id, digest, size, path, source, filename in connection.execute(
            """SELECT id, sha256, size, blob_path, source_url, original_filename
               FROM base.assets WHERE product_id=? AND blob_path IS NOT NULL
               AND sha256 IS NOT NULL AND rejection_reason IS NULL""",
            (product.id,),
        )
        if (asset_id, source, filename) in identities
    }
    assets = []
    for asset in product.assets:
        path = asset.blob_path
        if path is not None and (profile / path).is_file():
            assets.append(asset)
            continue
        previous = legacy.get(asset.id)
        if previous is not None and asset.sha256 in {None, previous[0]}:
            digest, size, path = previous
            asset = asset.model_copy(update={"sha256": digest, "size": size, "blob_path": path})
        else:
            asset = asset.model_copy(update={"blob_path": None})
        assets.append(asset)
    return product.model_copy(update={"assets": assets})


def catalog_for(
    base_path: Path, state_path: Path, owner_id: str, *, include_vendors: bool = False,
) -> Path:
    base = base_path.resolve()
    state_path = state_path.resolve()
    owner_digest = sha256(owner_id.encode()).hexdigest()
    lock = CACHE_LOCKS[int(owner_digest[:2], 16) % len(CACHE_LOCKS)]

    def revisions(source: sqlite3.Connection) -> tuple[str | None, str | None]:
        return _revision(source, owner_id), vendor_revision(source) if include_vendors else None

    with lock, connect(state_path) as source:
        for _ in range(3):
            source.execute("BEGIN")
            revision = revisions(source)
            if revision == (None, None):
                return base_path
            fingerprint = _fingerprint(base, revision)
            directory = state_path.parent / f".{state_path.name}.catalog-cache"
            directory.mkdir(mode=0o700, exist_ok=True)
            cache = directory / f"{owner_digest}.sqlite"
            if _cached(cache, fingerprint):
                return cache
            with TemporaryDirectory(prefix=".build-", dir=directory) as work:
                temporary = Path(work) / "catalog.sqlite"
                temporary.touch(mode=0o600)
                with closing(sqlite3.connect(temporary, uri=True)) as merged, merged:
                    merged.executescript(SCHEMA)
                    official_products = list(vendor_products(source)) if revision[1] else []
                    _merge_base(merged, base, official_products)
                    for product in official_products:
                        insert_product(merged, _vendor_product(merged, product, state_path.parent))
                    for row in source.execute(
                        """SELECT product_json FROM custom_catalog_products
                           WHERE owner_id = ? ORDER BY product_id""",
                        (owner_id,),
                    ):
                        insert_product(merged, Product.model_validate_json(row[0]))
                    version = int(merged.execute("PRAGMA base.user_version").fetchone()[0])
                    merged.execute(f"PRAGMA user_version = {version}")
                    merged.execute("CREATE TABLE custom_catalog_cache (fingerprint TEXT NOT NULL)")
                    merged.execute("INSERT INTO custom_catalog_cache VALUES (?)", (fingerprint,))
                source.rollback()
                with source:
                    source.execute("BEGIN IMMEDIATE")
                    if revisions(source) != revision or (
                        _fingerprint(base, revision) != fingerprint
                    ):
                        continue
                    if not _cached(cache, fingerprint):
                        _replace_cache(temporary, cache)
                    return cache
    raise CustomCatalogError("The catalog changed during refresh. Try again shortly", 503)
