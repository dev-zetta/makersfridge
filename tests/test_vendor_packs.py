from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image
from pydantic import HttpUrl

from makersfridge.models import Asset, AssetKind, BoxItem, Product, RightsStatus, utc_now
from makersfridge.storage import Catalog
from makersfridge.validation import sha256_file
from makersfridge.vendor_packs import (
    DEFAULT_REPOSITORY,
    NUMBERED_REGISTRY_NAME,
    REGISTRY_NAME,
    NumberedVendorRegistry,
    VendorManifest,
    VendorRegistry,
    build_vendor_packs,
    extract_vendor_assets,
    read_vendor_metadata,
)


def archived_asset(
    catalog: Catalog, name: str, data: bytes, kind: AssetKind, rights: RightsStatus,
) -> Asset:
    digest = sha256(data).hexdigest()
    suffix = Path(name).suffix
    relative = f"data/blobs/sha256/{digest[:2]}/{digest}{suffix}"
    path = catalog.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return Asset(
        id=f"asset-{Path(name).stem}", kind=kind, source_url=HttpUrl(f"https://example.org/{name}"),
        original_filename=name, media_type="application/octet-stream", sha256=digest,
        size=len(data), blob_path=relative, retrieved_at=utc_now(), rights_status=rights,
        license_url=(
            HttpUrl("https://example.org/license") if rights == RightsStatus.LICENSED else None
        ),
    )


def test_official_pack_preserves_product_identity_and_separates_asset_downloads(
    tmp_path: Path,
) -> None:
    source = Catalog(tmp_path / "source")
    timestamp = utc_now()
    raster = BytesIO()
    Image.new("RGB", (5, 5), "blue").save(raster, format="PNG")
    image = archived_asset(source, "preview.png", raster.getvalue(), AssetKind.IMAGE,
                           RightsStatus.LICENSED)
    model = archived_asset(source, "model.step", b"ISO-10303-21;\n", AssetKind.MODEL,
                           RightsStatus.LICENSED)
    restricted = archived_asset(source, "manual.pdf", b"vendor-manual", AssetKind.DOCUMENT,
                                RightsStatus.UNKNOWN)
    source.write_product(Product(
        id="official-rack-tab", name="Rack tab", supplier_id="bigtreetech",
        first_seen=timestamp, last_seen=timestamp, assets=[image, model, restricted],
        description_html="<b>Rack tab</b>", description_text="Rack tab",
        box_contents=[BoxItem(name="Board", linked_product_id="reference-board")],
    ))
    first = tmp_path / "first"
    second = tmp_path / "second"
    registry = build_vendor_packs(source, first, repository=DEFAULT_REPOSITORY, tag="first")
    other = build_vendor_packs(source, second, repository=DEFAULT_REPOSITORY, tag="later")
    vendor, = registry.vendors
    rebuilt, = other.vendors
    assert vendor.version == rebuilt.version
    assert vendor.metadata.sha256 == rebuilt.metadata.sha256
    assert vendor.metadata.url != rebuilt.metadata.url
    assert len(vendor.assets) == 1
    metadata = first / vendor.metadata.url.rsplit("/", 1)[1]
    assets = first / vendor.assets[0].url.rsplit("/", 1)[1]
    assert sha256_file(metadata) == vendor.metadata.sha256
    assert sha256_file(assets) == vendor.assets[0].sha256

    profile = tmp_path / "profile"
    record, = read_vendor_metadata(metadata, vendor, profile)
    assert record.id == "official-rack-tab"
    assert record.box_contents[0].linked_product_id == "reference-board"
    assert record.description_html == "" and record.description_text == "Rack tab"
    preview_asset, model_asset, restricted_asset = record.assets
    assert preview_asset.blob_path and (profile / preview_asset.blob_path).is_file()
    assert model_asset.blob_path and not (profile / model_asset.blob_path).exists()
    assert restricted_asset.blob_path is None
    assert str(restricted_asset.source_url) == "https://example.org/manual.pdf"

    extract_vendor_assets(assets, vendor, profile)
    assert (profile / model_asset.blob_path).read_bytes() == b"ISO-10303-21;\n"
    with ZipFile(assets) as zipped:
        assert b"https://example.org/license" in zipped.read("NOTICE.txt")


def test_numbered_versions_retire_hash_labels_without_changing_existing_pack_references(
    tmp_path: Path,
) -> None:
    catalog = Catalog(tmp_path / "source")
    timestamp = utc_now()

    def product(product_id: str, supplier: str, name: str) -> Product:
        return Product(
            id=product_id, name=name, supplier_id=supplier,
            first_seen=timestamp, last_seen=timestamp,
        )

    catalog.write_products((
        product("board-older", "bigtreetech", "Older board"),
        product("board-current", "bigtreetech", "Current board"),
        product("fan-other", "noctua", "Fan"),
    ))
    published = tmp_path / "published"
    legacy = build_vendor_packs(catalog, published, repository=DEFAULT_REPOSITORY, tag="first")

    migrated = tmp_path / "migrated"
    migrated_legacy = build_vendor_packs(
        catalog, migrated, repository=DEFAULT_REPOSITORY, tag="numbered",
        previous_registry=legacy,
    )
    first = NumberedVendorRegistry.model_validate_json(
        (migrated / NUMBERED_REGISTRY_NAME).read_bytes()
    )
    assert legacy == migrated_legacy == first.legacy()
    assert {path.name for path in migrated.iterdir()} == {REGISTRY_NAME, NUMBERED_REGISTRY_NAME}
    board, fan = first.vendors
    assert board.version == fan.version == 1
    assert board.content_id == legacy.vendors[0].version == board.changelog[0].content_id
    assert board.changelog[0].summary == "First numbered release with 2 products."
    assert set(board.product_digests) == {"board-current", "board-older"}

    catalog.product_path("board-older").unlink()
    catalog.write_products((
        product("board-current", "bigtreetech", "Improved board"),
        product("board-new", "bigtreetech", "New board"),
    ))
    release = tmp_path / "next"
    upgraded = build_vendor_packs(
        catalog, release, repository=DEFAULT_REPOSITORY, tag="next", supplier_ids=["bigtreetech"],
        previous_registry=first,
    )
    second_path = release / NUMBERED_REGISTRY_NAME
    second = NumberedVendorRegistry.model_validate_json(second_path.read_bytes())
    updated, carried = second.vendors
    assert updated.version == 2 and updated.content_id != board.content_id
    assert [entry.version for entry in updated.changelog] == [2, 1]
    assert updated.changelog[0].summary == "Added 1 product. Updated 1 product. Removed 1 product."
    assert updated.changelog[1] == board.changelog[0]
    assert updated.metadata.url.endswith(f"{updated.content_id}-metadata.zip")
    assert carried == fan
    assert upgraded == second.legacy() == VendorRegistry.model_validate_json(
        (release / REGISTRY_NAME).read_bytes()
    )
    contents = release / updated.metadata.url.rsplit("/", 1)[1]
    assert sha256_file(contents) == updated.metadata.sha256
    with ZipFile(contents) as archive:
        manifest = VendorManifest.model_validate_json(archive.read("manifest.json"))
    assert manifest.version == updated.content_id

    repeat = tmp_path / "repeat"
    build_vendor_packs(
        catalog, repeat, repository=DEFAULT_REPOSITORY, tag="repeat", previous_registry=second,
    )
    assert (repeat / NUMBERED_REGISTRY_NAME).read_bytes() == second_path.read_bytes()
    assert {path.name for path in repeat.iterdir()} == {REGISTRY_NAME, NUMBERED_REGISTRY_NAME}


@pytest.mark.parametrize("bad_member", ["../escape.txt", "invalid-sha256"])
def test_asset_archives_reject_invalid_entries_before_installing(
    tmp_path: Path, bad_member: str,
) -> None:
    source = Catalog(tmp_path / "source")
    timestamp = utc_now()
    source.write_product(Product(
        id="official-rack-tab", name="Rack tab", supplier_id="bigtreetech",
        first_seen=timestamp, last_seen=timestamp,
    ))
    registry = build_vendor_packs(source, tmp_path / "release", repository=DEFAULT_REPOSITORY,
                                  tag="first")
    vendor, = registry.vendors
    manifest = VendorManifest(schema_version=1, id=vendor.id, version=vendor.version)
    content = b"valid content"
    digest = sha256(content).hexdigest()
    other_digest = sha256(b"other content").hexdigest()
    valid_path = f"vendor-assets/{digest[:2]}/{digest}.txt"
    invalid_path = (
        f"vendor-assets/{other_digest[:2]}/{other_digest}.txt"
        if bad_member == "invalid-sha256" else bad_member
    )
    archive_path = tmp_path / "invalid-assets.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("manifest.json", manifest.model_dump_json())
        archive.writestr(valid_path, content)
        archive.writestr(invalid_path, content)
    profile = tmp_path / "profile"
    with pytest.raises(ValueError, match="Unsupported vendor ZIP entry|SHA-256 verification"):
        extract_vendor_assets(archive_path, vendor, profile)
    assert not (profile / valid_path).exists()
    assert not (tmp_path / "escape.txt").exists()
