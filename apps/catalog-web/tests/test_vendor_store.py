import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from makersfridge_web import vendor_catalogs as store
from makersfridge_web.state import connect, migrate
from pydantic import HttpUrl

from makersfridge.models import Asset, AssetKind, Product, RightsStatus
from makersfridge.storage import Catalog
from makersfridge.vendor_packs import VendorRegistry, build_vendor_packs

DATE = datetime(2026, 12, 12, tzinfo=UTC)
DRAWING = b"%PDF-1.4\nreviewed drawing"


def build_vendor(
    root: Path, tag: str, *, supplier: str = "bigtreetech", updated: bool = False,
) -> tuple[VendorRegistry, Path]:
    catalog = Catalog(root / "source")
    digest = sha256(DRAWING).hexdigest()
    drawing = catalog.blob_path(digest, ".pdf")
    drawing.parent.mkdir(parents=True, exist_ok=True)
    drawing.write_bytes(DRAWING)
    catalog.write_product(Product(
        id="official-control-board", name="Revised board" if updated else "Controller board",
        supplier_id=supplier, manufacturer="Test vendor", first_seen=DATE, last_seen=DATE,
        assets=[Asset(
            id="board-drawing", kind=AssetKind.DOCUMENT,
            source_url=HttpUrl("https://example.com/drawing.pdf"), original_filename="drawing.pdf",
            media_type="application/pdf", rights_status=RightsStatus.PERMISSIVE,
            license_url=HttpUrl("https://example.com/license"), sha256=digest, size=len(DRAWING),
            blob_path=drawing.relative_to(catalog.root).as_posix(), retrieved_at=DATE,
        )],
    ))
    if not updated:
        catalog.write_product(Product(
            id="retired-control-board", name="Earlier board", supplier_id=supplier,
            manufacturer="Test vendor", first_seen=DATE, last_seen=DATE,
        ))
    output = root / "packs"
    registry = build_vendor_packs(catalog, output, repository=store.CATALOG_REPOSITORY, tag=tag)
    return registry, output


def response(data: bytes) -> httpx.Response:
    return httpx.Response(200, stream=httpx.ByteStream(data), headers={
        "content-length": str(len(data)),
    })


def test_official_vendor_updates_preserve_ids_and_prior_offline_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = tmp_path / "profile" / "state.sqlite"
    migrate(state)
    first, first_packs = build_vendor(tmp_path / "first", "first")
    next_registry, next_packs = build_vendor(tmp_path / "second", "second", updated=True)
    other, other_packs = build_vendor(tmp_path / "other", "other", supplier="waveshare")
    packs = {"first": first_packs, "second": next_packs, "other": other_packs}

    def serve(request: httpx.Request) -> httpx.Response:
        tag, _, filename = request.url.path.removeprefix(
            f"/{store.CATALOG_REPOSITORY}/releases/download/"
        ).partition("/")
        return response((packs[tag] / filename).read_bytes())

    monkeypatch.setattr(store, "PublicNetworkTransport", lambda: httpx.MockTransport(serve))
    assert not store.setup_complete(state)
    store.complete_setup(state)
    store.set_vendor_hidden(state, "bigtreetech", True)
    assert store.hidden_vendors(state) == ("bigtreetech",)

    store.install_vendor(state, first.vendors[0])
    assert store.setup_complete(state)
    status, = store.installed_vendors(state)
    assert status.hidden and not status.offline
    with connect(state) as connection:
        initial = store.vendor_revision(connection)
        product, _ = store.vendor_products(connection)
    assert product.id == "official-control-board"
    assert product.assets[0].blob_path is not None
    drawing = state.parent / product.assets[0].blob_path
    assert not drawing.exists()

    store.install_vendor(state, first.vendors[0], offline=True)
    with connect(state) as connection:
        assert store.vendor_revision(connection) != initial
    assert drawing.read_bytes() == DRAWING
    assert store.installed_vendors(state)[0].offline
    store.install_vendor(state, next_registry.vendors[0])
    assert drawing.read_bytes() == DRAWING
    assert not store.installed_vendors(state)[0].offline
    with connect(state) as connection:
        assert store.vendor_revision(connection) != initial
        changed, retired = store.vendor_products(connection)
    assert changed.id == product.id and changed.name == "Revised board"
    assert retired.id == "retired-control-board" and not retired.active

    with pytest.raises(store.VendorCatalogError, match="owned by another vendor"):
        store.install_vendor(state, other.vendors[0])
    assert [installed.id for installed in store.installed_vendors(state)] == ["bigtreetech"]
    base = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(base)) as connection, connection:
        connection.execute("CREATE TABLE products (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO products VALUES ('official-control-board')")
    with pytest.raises(store.VendorCatalogError, match="conflicts with a bundled vendor"):
        store.install_vendor(state, other.vendors[0], base_path=base)
    store.set_vendor_hidden(state, "bigtreetech", False)
    assert not store.hidden_vendors(state)


def test_registry_cache_survives_disallowed_redirect_and_pack_digest_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = tmp_path / "state.sqlite"
    migrate(state)
    registry, packs = build_vendor(tmp_path / "release", "catalog-test")
    metadata = registry.vendors[0].metadata
    contents = (packs / metadata.url.rsplit("/", 1)[-1]).read_bytes()
    release_asset = (
        "https://release-assets.githubusercontent.com/github-production-release-asset/1/index"
        "?signature=temporary"
    )
    redirect_to = release_asset

    def serve(request: httpx.Request) -> httpx.Response:
        if str(request.url) == store.NUMBERED_REGISTRY_URL:
            return httpx.Response(404)
        if str(request.url) == store.REGISTRY_URL:
            return httpx.Response(302, headers={"Location": redirect_to})
        if str(request.url) == release_asset:
            return response(registry.model_dump_json().encode())
        if str(request.url) == metadata.url:
            return response(contents[:-1] + bytes([contents[-1] ^ 1]))
        pytest.fail(f"Unexpected download request to {request.url.host}")

    monkeypatch.setattr(store, "PublicNetworkTransport", lambda: httpx.MockTransport(serve))
    assert store.cached_registry(state) is None
    assert store.refresh_registry(state) == registry
    redirect_to = "https://example.com/untrusted-redirect"
    with pytest.raises(store.VendorCatalogError, match="unexpected address"):
        store.refresh_registry(state)
    assert store.cached_registry(state) == registry
    with pytest.raises(store.VendorCatalogError, match="failed its checksum"):
        store.install_vendor(state, registry.vendors[0])
    assert not store.installed_vendors(state)
    with connect(state) as connection:
        assert store.vendor_revision(connection) is None
