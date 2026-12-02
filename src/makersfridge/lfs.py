from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from itertools import batched
from pathlib import Path

from makersfridge.models import AssetKind
from makersfridge.storage import Catalog

LFS_POINTER_HEADER = b"version https://git-lfs.github.com/spec/v1"


def is_lfs_pointer(path: Path) -> bool:
    with path.open("rb") as stream:
        return stream.readline(len(LFS_POINTER_HEADER) + 2).rstrip(b"\r\n") == LFS_POINTER_HEADER


def fetch_catalog_images(catalog: Catalog) -> int:
    """Fetch display renditions and originals that have no display rendition."""
    images: dict[str, int] = {}
    for product in catalog.products():
        assets = [
            asset
            for asset in product.assets
            if asset.kind == AssetKind.IMAGE and asset.blob_path and not asset.rejection_reason
        ]
        rendered = {asset.parent_asset_id for asset in assets if asset.image_processing}
        for asset in assets:
            if not asset.image_processing and (asset.parent_asset_id or asset.id in rendered):
                continue
            path = asset.blob_path
            if (
                not path
                or not asset.sha256
                or asset.size is None
                or not re.fullmatch(
                    rf"data/blobs/sha256/{asset.sha256[:2]}/{asset.sha256}\.[a-z0-9]+", path
                )
            ):
                raise ValueError(f"Invalid catalog image blob for {product.id}/{asset.id}")
            images[path] = asset.size

    def available(relative: str) -> bool:
        path = catalog.root / relative
        return (
            path.is_file() and path.stat().st_size == images[relative] and not is_lfs_pointer(path)
        )

    missing = (path for path in images if not available(path))
    # Keep each Git LFS include argument below Windows' command-line length limit.
    for batch in batched(missing, 200):
        subprocess.run(
            ["git", "lfs", "pull", "--include=" + ",".join(batch), "--exclude="],
            cwd=catalog.root,
            check=True,
        )
        if any(not available(path) for path in batch):
            raise ValueError("Some catalog images are still unavailable after Git LFS pull")
    return len(images)


@dataclass(frozen=True)
class LfsReport:
    files: int
    bytes: int
    largest_file: int
    errors: tuple[str, ...]


def lfs_preflight(
    root: Path,
    *,
    max_total_bytes: int,
    max_file_bytes: int,
    require_git_lfs: bool = True,
) -> LfsReport:
    errors: list[str] = []
    if require_git_lfs:
        result = subprocess.run(
            ["git", "lfs", "version"],
            cwd=root,
            capture_output=True,
            check=False,
            text=True,
        )
        if result.returncode != 0:
            errors.append("Git LFS is not installed or is not available on PATH")
    blobs = [path for path in (root / "data" / "blobs").rglob("*") if path.is_file()]
    sizes = [path.stat().st_size for path in blobs]
    total = sum(sizes)
    largest = max(sizes, default=0)
    if total > max_total_bytes:
        errors.append(f"blob total {total} exceeds configured limit {max_total_bytes}")
    for path in blobs:
        size = path.stat().st_size
        if size > max_file_bytes:
            errors.append(
                f"{path.relative_to(root).as_posix()} is {size} bytes; limit is {max_file_bytes}"
            )
    return LfsReport(len(blobs), total, largest, tuple(errors))
