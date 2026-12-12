import json
import stat
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest
from PIL import Image
from pydantic import HttpUrl
from typer.testing import CliRunner

from makersfridge import catalog_bundle
from makersfridge.catalog_bundle import read_catalog_bundle
from makersfridge.cli import app
from makersfridge.models import Asset, AssetKind, BoxItem, Product, Region, Variant, utc_now
from makersfridge.storage import Catalog

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nEND-ISO-10303-21;\n"
MANIFEST = b'{"schema_version":1,"id":"maker-works","name":"Maker Works"}'


def product(assets: list[Asset] | None = None) -> Product:
    timestamp = utc_now()
    return Product(
        id="rack-tab",
        name="Rack tab",
        supplier_id="maker-works",
        manufacturer="Maker Works",
        first_seen=timestamp,
        last_seen=timestamp,
        description_html="<b>Rack tab</b>",
        description_text="A tab for a rack.",
        assets=assets or [],
    )


def asset(content: bytes, suffix: str = ".step", kind: AssetKind = AssetKind.MODEL) -> Asset:
    digest = sha256(content).hexdigest()
    return Asset(
        id=f"tab-{kind.value}",
        kind=kind,
        source_url=HttpUrl("https://example.org/rack-tab"),
        original_filename=f"rack-tab{suffix}",
        media_type="application/octet-stream",
        sha256=digest,
        size=len(content),
        blob_path=f"blobs/sha256/{digest[:2]}/{digest}{suffix}",
        retrieved_at=utc_now(),
    )


def zip_entries(
    record: Product,
    entries: list[tuple[str | ZipInfo, bytes]] | None = None,
    *,
    manifest: bytes = MANIFEST,
) -> BytesIO:
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr(f"products/{record.id}.json", record.model_dump_json())
        for path, content in entries or []:
            archive.writestr(path, content)
    return buffer


def test_pack_catalog_from_source_checkout_and_validate_round_trip(tmp_path: Path) -> None:
    source = Catalog(tmp_path / "source")
    model = asset(STEP)
    model.blob_path = f"data/{model.blob_path}"
    assert model.blob_path is not None
    model_path = source.root / model.blob_path
    model_path.parent.mkdir(parents=True)
    model_path.write_bytes(STEP)
    source.write_product(product([model]))
    manifest = tmp_path / "sample.zip"
    parameters = [
        "pack-catalog", "--id", "maker-works", "--name", "Maker Works",
        "--root", str(source.root), "--product-id", "rack-tab", "--output", str(manifest),
    ]
    command = CliRunner()
    result = command.invoke(app, parameters)
    assert result.exit_code == 0, result.output
    with manifest.open("rb") as stream:
        bundle = read_catalog_bundle(stream)
    assert (bundle.id, bundle.name) == ("maker-works", "Maker Works")
    imported, = bundle.products
    assert imported.id == "rack-tab"
    assert imported.description_html == ""
    assert imported.description_text == "A tab for a rack."
    imported_model, = imported.assets
    assert imported_model.media_type == "model/step"
    assert bundle.blobs == {asset(STEP).blob_path: STEP}
    original = manifest.read_bytes()
    result = command.invoke(app, parameters)
    assert result.exit_code != 0
    assert manifest.read_bytes() == original


def test_metadata_only_with_public_asset_source_and_verified_raster() -> None:
    metadata_only = asset(STEP)
    metadata_only = metadata_only.model_copy(
        update={"blob_path": None, "sha256": None, "size": None, "retrieved_at": None}
    )
    image = BytesIO()
    Image.new("RGB", (4, 4), "blue").save(image, format="PNG")
    raster = asset(image.getvalue(), ".png", AssetKind.IMAGE)
    assert raster.blob_path is not None
    bundle = read_catalog_bundle(
        zip_entries(product([metadata_only, raster]), [(raster.blob_path, image.getvalue())])
    )
    assert bundle.products[0].assets[0].blob_path is None
    assert str(bundle.products[0].assets[0].source_url) == "https://example.org/rack-tab"
    assert bundle.products[0].assets[1].media_type == "image/png"


@pytest.mark.parametrize("filename", ["../outside.json", "products/../rack-tab.json", "db.sqlite"])
def test_rejects_files_outside_bundle_format(filename: str) -> None:
    bundle = zip_entries(product(), [(filename, b"unrecognized")])
    with pytest.raises(ValueError, match="Unsupported catalog ZIP entry"):
        read_catalog_bundle(bundle)


def test_rejects_symlink_and_duplicate_entries() -> None:
    link = ZipInfo("products/link.json")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ValueError, match="Unsupported catalog ZIP entry"):
        read_catalog_bundle(zip_entries(product(), [(link, b"rack-tab.json")]))
    with pytest.warns(UserWarning, match="Duplicate name"):
        duplicate = zip_entries(product(), [("manifest.json", MANIFEST)])
    with pytest.raises(ValueError, match="Duplicate catalog ZIP entry"):
        read_catalog_bundle(duplicate)


def test_rejects_raw_sqlite_and_unknown_manifest_version() -> None:
    with pytest.raises(ValueError, match="versioned catalog ZIP"):
        read_catalog_bundle(BytesIO(b"SQLite format 3\x00" + bytes(100)))
    manifest = json.dumps({"schema_version": 2, "id": "maker-works", "name": "Maker Works"})
    with pytest.raises(ValueError, match="schema_version"):
        read_catalog_bundle(zip_entries(product(), manifest=manifest.encode()))


def test_checks_size_limits_before_reading_members(monkeypatch: pytest.MonkeyPatch) -> None:
    bundle = zip_entries(product())
    monkeypatch.setattr(catalog_bundle, "MAX_CATALOG_BUNDLE_BYTES", 100)
    with pytest.raises(ValueError, match="64 MiB"):
        read_catalog_bundle(bundle)
    monkeypatch.setattr(catalog_bundle, "MAX_CATALOG_BUNDLE_BYTES", 64 * 1024**2)
    monkeypatch.setattr(catalog_bundle, "MAX_EXPANDED_BYTES", 100)
    with pytest.raises(ValueError, match="expanded"):
        read_catalog_bundle(bundle)


def test_rejects_missing_extra_and_mismatched_hash_blobs() -> None:
    model = asset(STEP)
    assert model.blob_path is not None
    with pytest.raises(ValueError, match="blob entries must match"):
        read_catalog_bundle(zip_entries(product([model])))
    with pytest.raises(ValueError, match="blob entries must match"):
        read_catalog_bundle(zip_entries(product(), [(model.blob_path, STEP)]))
    changed = STEP.replace(b"HEADER", b"CHNGED")
    with pytest.raises(ValueError, match="SHA-256"):
        read_catalog_bundle(zip_entries(product([model]), [(model.blob_path, changed)]))


def test_rejects_non_raster_content_even_with_matching_hash() -> None:
    payload = b"<html>not an image</html>"
    image = asset(payload, ".png", AssetKind.IMAGE)
    assert image.blob_path is not None
    with pytest.raises(ValueError, match="Invalid PNG"):
        read_catalog_bundle(zip_entries(product([image]), [(image.blob_path, payload)]))


def test_rejects_3mf_with_unrelated_binary_payload() -> None:
    source = BytesIO()
    with ZipFile(source, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("_rels/.rels", "<Relationships/>")
        archive.writestr("3D/3dmodel.model", "<model/>")
        archive.writestr("other/launcher.exe", b"unrelated executable data")
    content = source.getvalue()
    model = asset(content, ".3mf")
    assert model.blob_path is not None
    with pytest.raises(ValueError, match="only model and texture files"):
        read_catalog_bundle(zip_entries(product([model]), [(model.blob_path, content)]))


def test_3mf_expansion_budget_is_shared_across_assets(monkeypatch: pytest.MonkeyPatch) -> None:
    assets = []
    entries = []
    for number in (1, 2):
        source = BytesIO()
        with ZipFile(source, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("_rels/.rels", "<Relationships/>")
            model = f"<model id='{number}'><!--{' ' * 14_000}--></model>"
            archive.writestr("3D/3dmodel.model", model)
        content = source.getvalue()
        package = asset(content, ".3mf")
        package.id = f"model-{number}"
        assert package.blob_path is not None
        assets.append(package)
        entries.append((package.blob_path, content))
    bundle = zip_entries(product(assets), entries)
    monkeypatch.setattr(catalog_bundle, "MAX_EXPANDED_BYTES", 20_000)
    with pytest.raises(ValueError, match="aggregate expanded size"):
        read_catalog_bundle(bundle)


@pytest.mark.parametrize("price", ["-1", "Infinity", "1e1000", "9999999999999"])
def test_rejects_unsafe_commerce_values(price: str) -> None:
    record = product()
    record.variants = [Variant(
        region=Region.GLOBAL, variant_id="std", title="Standard", price=price, currency="USD",
    )]
    with pytest.raises(ValueError, match="unsigned finite decimal"):
        read_catalog_bundle(zip_entries(record))


def test_rejects_metadata_controls_and_dangling_product_links() -> None:
    record = product()
    record.description_text = "Unsafe null \x00 character."
    with pytest.raises(ValueError, match="invalid control characters"):
        read_catalog_bundle(zip_entries(record))
    record.description_text = ""
    record.box_contents = [BoxItem(name="Missing part", linked_product_id="missing")]
    with pytest.raises(ValueError, match="references a product outside the bundle"):
        read_catalog_bundle(zip_entries(record))
