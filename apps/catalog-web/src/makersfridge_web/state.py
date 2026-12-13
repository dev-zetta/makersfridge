from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS = [
    """
    CREATE TABLE users (
      id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
      password_hash TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0,
      active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
    );
    CREATE TABLE invites (
      token_hash TEXT PRIMARY KEY, created_by TEXT NOT NULL REFERENCES users(id),
      expires_at TEXT NOT NULL, used_at TEXT, used_by TEXT REFERENCES users(id)
    );
    CREATE TABLE sessions (
      token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      csrf_token TEXT NOT NULL, expires_at TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE login_attempts (
      identity TEXT PRIMARY KEY, failures INTEGER NOT NULL, window_started TEXT NOT NULL,
      blocked_until TEXT
    );
    CREATE TABLE lists (
      id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), name TEXT NOT NULL,
      region TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE list_acl (
      list_id TEXT NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
      user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      role TEXT NOT NULL CHECK(role IN ('viewer', 'editor')),
      PRIMARY KEY(list_id, user_id)
    );
    CREATE TABLE list_items (
      id TEXT PRIMARY KEY, list_id TEXT NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
      product_id TEXT NOT NULL, variant_id TEXT, quantity INTEGER NOT NULL CHECK(quantity > 0),
      notes TEXT NOT NULL DEFAULT '', captured_price TEXT, captured_currency TEXT,
      captured_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
      UNIQUE(list_id, product_id, variant_id)
    );
    CREATE INDEX sessions_user ON sessions(user_id);
    CREATE INDEX list_items_list ON list_items(list_id);
    """,
    """
    CREATE TABLE list_builds (
      list_id TEXT PRIMARY KEY REFERENCES lists(id) ON DELETE CASCADE,
      status TEXT NOT NULL DEFAULT 'planned'
        CHECK(status IN ('planned', 'in_progress', 'paused', 'completed')),
      notes TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
    );
    CREATE TABLE list_item_progress (
      item_id TEXT PRIMARY KEY REFERENCES list_items(id) ON DELETE CASCADE,
      completed_quantity INTEGER NOT NULL DEFAULT 0 CHECK(completed_quantity >= 0),
      updated_at TEXT NOT NULL
    );
    CREATE TABLE build_steps (
      id TEXT PRIMARY KEY, list_id TEXT NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
      label TEXT NOT NULL, completed INTEGER NOT NULL DEFAULT 0 CHECK(completed IN (0, 1)),
      completed_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE INDEX build_steps_list ON build_steps(list_id, created_at, id);
    """,
    """
    CREATE TABLE library_models (
      id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      title TEXT NOT NULL, description TEXT NOT NULL, filename TEXT NOT NULL, format TEXT NOT NULL,
      media_type TEXT NOT NULL, size INTEGER NOT NULL CHECK(size > 0), sha256 TEXT NOT NULL,
      created_at TEXT NOT NULL, published_at TEXT
    );
    CREATE INDEX library_models_owner ON library_models(owner_id, created_at DESC, id DESC);
    CREATE INDEX library_models_published ON library_models(published_at DESC, id DESC)
      WHERE published_at IS NOT NULL;
    CREATE TABLE library_model_files (
      model_id TEXT PRIMARY KEY REFERENCES library_models(id) ON DELETE CASCADE,
      data BLOB NOT NULL
    );
    CREATE TABLE model_import_tokens (
      owner_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      token_digest TEXT NOT NULL UNIQUE, expires_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE custom_catalogs (
      owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, id TEXT NOT NULL,
      name TEXT NOT NULL, product_count INTEGER NOT NULL, updated_at TEXT NOT NULL,
      PRIMARY KEY (owner_id, id)
    );
    CREATE TABLE custom_catalog_revisions (
      owner_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, revision TEXT NOT NULL
    );
    CREATE TABLE custom_catalog_products (
      owner_id TEXT NOT NULL, catalog_id TEXT NOT NULL, product_id TEXT NOT NULL,
      product_json TEXT NOT NULL, retired INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (owner_id, product_id),
      FOREIGN KEY (owner_id, catalog_id) REFERENCES custom_catalogs(owner_id, id) ON DELETE CASCADE
    );
    CREATE INDEX custom_catalog_products_catalog ON custom_catalog_products(owner_id, catalog_id);
    CREATE TABLE custom_catalog_blobs (
      owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, sha256 TEXT NOT NULL,
      data BLOB NOT NULL,
      PRIMARY KEY (owner_id, sha256)
    );
    CREATE TABLE custom_catalog_assets (
      owner_id TEXT NOT NULL, product_id TEXT NOT NULL, asset_id TEXT NOT NULL,
      sha256 TEXT NOT NULL,
      PRIMARY KEY (owner_id, product_id, asset_id),
      FOREIGN KEY (owner_id, product_id)
        REFERENCES custom_catalog_products(owner_id, product_id) ON DELETE CASCADE,
      FOREIGN KEY (owner_id, sha256)
        REFERENCES custom_catalog_blobs(owner_id, sha256) DEFERRABLE INITIALLY DEFERRED
    );
    CREATE INDEX custom_catalog_assets_blob ON custom_catalog_assets(owner_id, sha256);
    """,
    """
    CREATE TABLE vendor_catalogs (
      id TEXT PRIMARY KEY, name TEXT NOT NULL, version TEXT NOT NULL,
      product_count INTEGER NOT NULL CHECK(product_count >= 0),
      offline INTEGER NOT NULL CHECK(offline IN (0, 1))
    );
    CREATE TABLE vendor_catalog_products (
      product_id TEXT PRIMARY KEY, vendor_id TEXT NOT NULL REFERENCES vendor_catalogs(id),
      product_json TEXT NOT NULL, retired INTEGER NOT NULL CHECK(retired IN (0, 1))
    );
    CREATE INDEX vendor_catalog_products_vendor ON vendor_catalog_products(vendor_id);
    CREATE TABLE hidden_vendor_catalogs (vendor_id TEXT PRIMARY KEY);
    CREATE TABLE vendor_catalog_settings (
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),
      setup_complete INTEGER NOT NULL DEFAULT 0 CHECK(setup_complete IN (0, 1)),
      revision TEXT, registry_json BLOB
    );
    INSERT INTO vendor_catalog_settings(singleton) VALUES (1);
    """,
    """
    CREATE TABLE list_items_regional (
      id TEXT PRIMARY KEY, list_id TEXT NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
      product_id TEXT NOT NULL, variant_id TEXT, source_region TEXT NOT NULL,
      quantity INTEGER NOT NULL CHECK(quantity > 0),
      notes TEXT NOT NULL DEFAULT '', captured_price TEXT, captured_currency TEXT,
      captured_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
      UNIQUE(list_id, product_id, source_region, variant_id)
    );
    INSERT INTO list_items_regional
      (id, list_id, product_id, variant_id, source_region, quantity, notes, captured_price,
       captured_currency, captured_at, created_at, updated_at)
      SELECT i.id, i.list_id, i.product_id, i.variant_id, l.region, i.quantity, i.notes,
             i.captured_price, i.captured_currency, i.captured_at, i.created_at, i.updated_at
      FROM list_items i JOIN lists l ON l.id=i.list_id;

    -- Preserve progress while replacing the table it references.
    CREATE TEMP TABLE saved_list_item_progress AS SELECT * FROM list_item_progress;
    DROP TABLE list_item_progress;
    DROP TABLE list_items;
    ALTER TABLE list_items_regional RENAME TO list_items;
    CREATE INDEX list_items_list ON list_items(list_id);
    CREATE TABLE list_item_progress (
      item_id TEXT PRIMARY KEY REFERENCES list_items(id) ON DELETE CASCADE,
      completed_quantity INTEGER NOT NULL DEFAULT 0 CHECK(completed_quantity >= 0),
      updated_at TEXT NOT NULL
    );
    INSERT INTO list_item_progress SELECT * FROM saved_list_item_progress;
    DROP TABLE saved_list_item_progress;
    """,
    """
    CREATE TABLE projects (
      id TEXT PRIMARY KEY, list_id TEXT NOT NULL UNIQUE REFERENCES lists(id) ON DELETE CASCADE,
      name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
      notes TEXT NOT NULL DEFAULT '', printer TEXT NOT NULL DEFAULT '',
      material TEXT NOT NULL DEFAULT '',
      links_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    """,
]


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    try:
        yield connection
    finally:
        connection.close()


def migrate(path: Path) -> int:
    with connect(path) as connection:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        for index, migration in enumerate(MIGRATIONS[version:], start=version + 1):
            with connection:
                connection.executescript(
                    f"BEGIN IMMEDIATE;\n{migration}\nPRAGMA user_version = {index};\nCOMMIT;"
                )
        return len(MIGRATIONS)
