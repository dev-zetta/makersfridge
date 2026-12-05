import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import pytest
from typer.testing import CliRunner

from makersfridge.cli import app
from makersfridge.model_submission import (
    ModelSubmission,
    import_model_submission,
    write_model_submission,
)
from makersfridge.models import Product, RightsStatus
from makersfridge.release import build_data_packs, verify_installed_catalog
from makersfridge.storage import Catalog
from makersfridge.validation import validate_catalog

STL = b"""solid triangle
facet normal 0 0 1
outer loop
vertex 0 0 0
vertex 1 0 0
vertex 0 1 0
endloop
endfacet
endsolid triangle
"""
MODEL_ID = "c9c06c490c6944f9b4255ddc2ffc791f"
AUTHOR = "Model designer"
SOURCE = "https://example.org/models/triangle"
LICENSE = "https://example.org/models/triangle/license"


def submission(filename: str = "Triangle Ž.stl") -> ModelSubmission:
    return ModelSubmission(
        id=MODEL_ID,
        name="Triangle",
        description="A triangle for test releases.",
        filename=filename,
        size=len(STL),
        sha256=hashlib.sha256(STL).hexdigest(),
    )


def write_bundle(path: Path, metadata: ModelSubmission, content: bytes = STL) -> None:
    with path.open("wb") as stream:
        write_model_submission(stream, metadata, content)


def test_submission_cli_stages_model_for_future_release_packs(tmp_path: Path) -> None:
    bundle = tmp_path / "submission.zip"
    write_bundle(bundle, submission())
    catalog = Catalog(tmp_path / "checkout")
    catalog.root.mkdir()
    runner = CliRunner()
    arguments = [
        "import-model-submission", str(bundle), "--root", str(catalog.root),
        "--author", AUTHOR, "--source-url", SOURCE, "--license-url", LICENSE,
    ]
    first = runner.invoke(app, arguments)
    assert first.exit_code == 0, first.output
    product = catalog.load_product(f"custom-{MODEL_ID}")
    path = catalog.product_path(product.id)
    canonical = path.read_bytes()
    second = runner.invoke(app, arguments)
    assert second.exit_code == 0, second.output
    assert path.read_bytes() == canonical
    assert product.supplier_id == "community-models"
    assert product.manufacturer == AUTHOR
    asset = product.assets[0]
    assert str(asset.source_url) == SOURCE
    assert str(asset.license_url) == LICENSE
    assert asset.rights_status == RightsStatus.LICENSED
    assert validate_catalog(catalog) == []

    packs = tmp_path / "packs"
    manifest = build_data_packs(catalog, packs, revision="custom-model-release")
    installed = tmp_path / "installed"
    for pack in manifest.packs:
        with ZipFile(packs / pack.name) as archive:
            archive.extractall(installed)
    verify_installed_catalog(installed, full_hash=True)
    with closing(sqlite3.connect(installed / "catalog.sqlite")) as db:
        (blob_path,) = db.execute(
            "SELECT blob_path FROM assets WHERE product_id = ? AND id = ?", (product.id, asset.id)
        ).fetchone()
    assert (installed / blob_path).read_bytes() == STL


def test_invalid_or_conflicting_submissions_do_not_replace_records(tmp_path: Path) -> None:
    bundle = tmp_path / "submission.zip"
    catalog = Catalog(tmp_path / "checkout")

    def stage() -> Product:
        return import_model_submission(
            catalog, bundle, author=AUTHOR, source_url=SOURCE, license_url=LICENSE
        )

    write_bundle(bundle, submission(), STL.replace(b"vertex 0 0 0", b"vertex 1 0 0"))
    with pytest.raises(ValueError, match="hash"):
        stage()
    assert not list(catalog.products_dir.glob("*.json"))
    assert not list(catalog.blobs_dir.rglob("*.stl"))

    write_bundle(bundle, submission())
    product = stage()
    write_bundle(bundle, submission("Different.stl"))
    with pytest.raises(ValueError, match="different record"):
        stage()
    assert catalog.load_product(product.id) == product
    assert len(list(catalog.blobs_dir.rglob("*.stl"))) == 1


def test_submission_rejects_unexpected_zip_entries(tmp_path: Path) -> None:
    bundle = tmp_path / "submission.zip"
    with ZipFile(bundle, "w") as archive:
        archive.writestr("submission.json", submission().model_dump_json())
        archive.writestr("../model", STL)
    with pytest.raises(ValueError, match="contain submission.json and model"):
        import_model_submission(
            Catalog(tmp_path / "checkout"),
            bundle,
            author=AUTHOR,
            source_url=SOURCE,
            license_url=LICENSE,
        )
    assert not (tmp_path / "model").exists()
