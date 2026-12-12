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
    VendorManifest,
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
