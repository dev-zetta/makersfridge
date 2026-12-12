from hashlib import sha256
from pathlib import Path
from shutil import copyfile

import pytest
from makersfridge_web import vendor_catalogs
from makersfridge_web.catalog import product_detail
from makersfridge_web.custom_catalogs import catalog_for
from makersfridge_web.state import migrate

from makersfridge.database import build_database
from makersfridge.models import Asset, AssetKind, Product, utc_now
from makersfridge.storage import Catalog
from makersfridge.vendor_packs import DEFAULT_REPOSITORY, PackFile, build_vendor_packs


def test_official_pack_preserves_legacy_references_and_matching_local_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = Catalog(tmp_path / "legacy")
    source = Catalog(tmp_path / "source")
    timestamp = utc_now()
    content = b"original vendor STEP file"
    digest = sha256(content).hexdigest()
    relative = f"data/blobs/sha256/{digest[:2]}/{digest}.step"
    blob = original.root / relative
    blob.parent.mkdir(parents=True)
    blob.write_bytes(content)
    part = Product(
        id="original-controller", name="Original controller", supplier_id="bigtreetech",
        first_seen=timestamp, last_seen=timestamp,
        assets=[Asset(
            id="board-step", source_url="https://example.com/board.step", kind=AssetKind.MODEL,
            original_filename="board.step", media_type="application/step", size=len(content),
            sha256=digest, blob_path=relative, retrieved_at=timestamp,
        )],
    )
    original.write_product(part)
    original.write_product(part.model_copy(update={
        "id": "old-board", "name": "Board from an old list", "assets": [],
    }))
    base = original.root / "catalog.sqlite"
    build_database(original, base)

    updated = part.model_copy(update={"name": "Updated controller"})
    source_blob = source.root / relative
    source_blob.parent.mkdir(parents=True)
    source_blob.write_bytes(content)
    source.write_product(updated)
    output = tmp_path / "packs"
    registry = build_vendor_packs(source, output, repository=DEFAULT_REPOSITORY, tag="test-build")
    vendor = registry.vendors[0]
    assert not vendor.assets

    def download(pack: PackFile, destination: Path) -> None:
        copyfile(output / pack.url.rsplit("/", 1)[-1], destination)

    monkeypatch.setattr(vendor_catalogs, "_download_pack", download)
    state = tmp_path / "profile/state.sqlite"
    migrate(state)
    vendor_catalogs.install_vendor(state, vendor, base_path=base)

    merged = catalog_for(base, state, "local-user", include_vendors=True)
    retained = product_detail(merged, part.id)
    assert retained is not None and retained["name"] == updated.name
    assert retained["assets"][0]["blob_path"] == relative
    assert retained["assets"][0]["sha256"] == digest
    old_board = product_detail(merged, "old-board")
    assert old_board is not None and not old_board["active"]
