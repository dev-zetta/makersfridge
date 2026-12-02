from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from makersfridge.lfs import LFS_POINTER_HEADER, fetch_catalog_images, lfs_preflight
from makersfridge.models import Asset, AssetKind, ImageProcessing, Product
from makersfridge.storage import Catalog


@patch("makersfridge.lfs.subprocess.run")
def test_lfs_preflight_reports_limits(run: Mock, tmp_path: Path) -> None:
    run.return_value = Mock(returncode=0)
    blobs = tmp_path / "data/blobs/sha256/aa"
    blobs.mkdir(parents=True)
    (blobs / "a.bin").write_bytes(b"1234")
    report = lfs_preflight(tmp_path, max_total_bytes=3, max_file_bytes=3)
    assert report.files == 1
    assert report.bytes == 4
    assert len(report.errors) == 2


@patch("makersfridge.lfs.subprocess.run")
def test_lfs_preflight_requires_git_lfs(run: Mock, tmp_path: Path) -> None:
    run.return_value = Mock(returncode=1)
    report = lfs_preflight(tmp_path, max_total_bytes=10, max_file_bytes=10)
    assert "not installed" in report.errors[0]


@patch("makersfridge.lfs.subprocess.run")
def test_fetch_images_hydrates_display_rendition_and_unduplicated_original(
    run: Mock, tmp_path: Path
) -> None:
    catalog = Catalog(tmp_path)
    now = datetime(2026, 12, 2, tzinfo=UTC)

    def asset(name: str, hash_char: str) -> Asset:
        checksum = hash_char * 64
        return Asset(
            id=name,
            kind=AssetKind.IMAGE,
            source_url="https://example.com/image.png",
            original_filename=f"{name}.png",
            media_type="image/png",
            sha256=checksum,
            size=5,
            blob_path=catalog.blob_path(checksum, ".png").relative_to(tmp_path).as_posix(),
        )

    source = asset("source-image", "a")
    display = asset("display-image", "b")
    display.parent_asset_id = source.id
    display.image_processing = ImageProcessing(
        source_sha256="a" * 64,
        source_width=20,
        source_height=20,
        output_width=800,
        output_height=800,
    )
    original = asset("original-image", "c")
    catalog.write_product(
        Product(
            id="test-item",
            name="Test item",
            first_seen=now,
            last_seen=now,
            assets=[source, display, original],
        )
    )
    wanted = [catalog.blob_path(char * 64, ".png") for char in ("b", "c")]
    for path in wanted:
        path.parent.mkdir(parents=True)
        path.write_bytes(LFS_POINTER_HEADER + b"\n")

    def download(*_args: object, **_kwargs: object) -> None:
        for path in wanted:
            path.write_bytes(b"image")

    run.side_effect = download
    assert fetch_catalog_images(catalog) == 2
    included = ",".join(path.relative_to(tmp_path).as_posix() for path in wanted)
    run.assert_called_once_with(
        ["git", "lfs", "pull", "--include=" + included, "--exclude="],
        cwd=tmp_path,
        check=True,
    )
    assert fetch_catalog_images(catalog) == 2
    run.assert_called_once()
