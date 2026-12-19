"""Contract between reviewed LRS sources, catalog records and the offline pack."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from makersfridge.models import AssetKind, RightsStatus
from makersfridge.storage import Catalog
from makersfridge.suppliers.adapters import reference_product
from makersfridge.suppliers.catalog import load_pilots
from makersfridge.vendor_packs import (
    DEFAULT_REPOSITORY,
    build_vendor_packs,
    extract_vendor_assets,
    read_vendor_metadata,
)

ROOT = Path(__file__).parents[1]
FAMILIES = (35, 50, 75, 100, 150, 200, 350)


def test_lrs_variants_keep_drawing_provenance_and_shared_mounts() -> None:
    sources = load_pilots(ROOT / "config/supplier-pilots.json")
    catalog = Catalog(ROOT)
    ids = {
        f"mean-well-lrs-{family}-{voltage}"
        for family in FAMILIES for voltage in (5, 12, 24)
        if (family, voltage) != (150, 5)
    }
    reviewed = json.loads((ROOT / "docs/mean-well-sources.json").read_text())
    evidence = {entry["series"]: entry for entry in reviewed}
    pilots = {s.id: s for s in sources if s.supplier_id == "mean-well"}
    assert ids <= pilots.keys()
    for product_id in ids:
        record = catalog.load_product(product_id)
        pilot = reference_product(pilots[product_id], record.last_seen)
        assert pilot.measurements == record.measurements
        assert pilot.specifications == record.specifications
        assert pilot.related_links == record.related_links
        assert [a.id for a in pilot.assets] == [a.id for a in record.assets]
        part, = record.part_numbers
        family, voltage = part.rsplit("-", 1)
        assert product_id == "mean-well-" + part.lower()
        info = evidence[family]
        for item in record.measurements:
            assert str(item.provenance.source_url) == info["drawing"]["url"]
            assert item.applies_to == (family if item.unit == "mm" else part)
        measured = {m.label: m.numeric_value for m in record.measurements}
        assert measured["Output voltage"] == int(voltage)
        current = measured["Rated current"]
        assert current and current * int(voltage) == measured["Rated power"]
        assert measured["Case height"] == 30
        assert info["manufacturer_cad"]["source_url"] in {
            str(link.url) for link in record.related_links
        }
        model, = [a for a in record.assets if a.kind == AssetKind.MODEL]
        assert model.applies_to_skus == [part]
        assert model.sha256 == info["mounting_step"]["sha256"]
        assert model.sha256 != info["manufacturer_cad"]["member_sha256"]
        assert model.rights_status == RightsStatus.PERMISSIVE and model.license_url
        assert model.original_filename == info["mounting_step"]["filename"]
        photo, = [a for a in record.assets if a.kind == AssetKind.IMAGE]
        assert str(photo.source_url) == info["photo"]["image_url"]
        assert photo.rights_status == RightsStatus.UNKNOWN


def test_vendor_pack_includes_only_authored_mounting_references(tmp_path: Path) -> None:
    source = Catalog(tmp_path / "source")
    archive = Catalog(ROOT)
    for path in archive.products_dir.glob("mean-well-lrs-*.json"):
        product = archive.load_product(path.stem)
        for asset in product.assets:
            if asset.kind == AssetKind.MODEL and asset.blob_path:
                data = (ROOT / asset.blob_path).read_bytes()
                if data.startswith(b"version https://git-lfs.github.com/spec/"):
                    pytest.skip("Materialized STEP models required")
                target = source.root / asset.blob_path
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
        source.write_product(product)
    packs = tmp_path / "output"
    registry = build_vendor_packs(source, packs, repository=DEFAULT_REPOSITORY, tag="fixture")
    vendor, = registry.vendors
    cache = tmp_path / "cache"
    products = read_vendor_metadata(packs / Path(vendor.metadata.url).name, vendor, cache)
    assert len(products) == 20
    assert not list(cache.rglob("*.*"))
    for pack in vendor.assets:
        extract_vendor_assets(packs / Path(pack.url).name, vendor, cache)
    assert len(list(cache.rglob("*.step"))) == 7
    for product in products:
        asset, = [asset for asset in product.assets if asset.blob_path]
        assert asset.kind == AssetKind.MODEL
        content = (cache / asset.blob_path).read_bytes()
        assert sha256(content).hexdigest() == asset.sha256
        assert content.startswith(b"ISO-10303-21;") and b"MIT License" in content
