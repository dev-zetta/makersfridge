from __future__ import annotations

import errno
import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from makersfridge.models import Product, RunManifest


def require_product_retention(existing_ids: Iterable[str], candidate_ids: Iterable[str]) -> None:
    missing = sorted(set(existing_ids).difference(candidate_ids))
    if missing:
        examples = ", ".join(missing[:10])
        raise ValueError(f"Catalog would lose {len(missing)} archived product(s): {examples}")


def snapshot_identity(root: Path) -> str:
    """Identify the authoritative JSON and reviewed rules, independent of checkout path."""
    digest = hashlib.sha256()
    for relative in ("data/products", "config"):
        directory = root / relative
        files = directory.rglob("*.json") if relative == "config" else directory.glob("*.json")
        for path in sorted(files):
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()


def canonical_json(model: Product | RunManifest | dict[str, Any]) -> str:
    payload = model if isinstance(model, dict) else model.model_dump(mode="json", exclude_none=True)
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def atomic_write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "wb" if isinstance(content, bytes) else "w"
    kwargs: dict[str, Any] = {} if isinstance(content, bytes) else {"encoding": "utf-8"}
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary_path = Path(temporary)
    try:
        with os.fdopen(fd, mode, **kwargs) as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary_path.replace(path)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


def copy_verified_blob(source: Path, destination: Path, expected_digest: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    temporary_path = Path(temporary)
    digest = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as target, source.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                target.write(chunk)
            if digest.hexdigest() != expected_digest:
                raise ValueError(f"source blob failed integrity verification: {source.name}")
            target.flush()
            os.fsync(target.fileno())
        temporary_path.chmod(0o644)
        temporary_path.replace(destination)
    finally:
        temporary_path.unlink(missing_ok=True)


class Catalog:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.products_dir = root / "data" / "products"
        self.blobs_dir = root / "data" / "blobs" / "sha256"

    def product_path(self, product_id: str) -> Path:
        return self.products_dir / f"{product_id}.json"

    def load_product(self, product_id: str) -> Product:
        return Product.model_validate_json(self.product_path(product_id).read_text("utf-8"))

    def products(self) -> list[Product]:
        return [
            Product.model_validate_json(path.read_text("utf-8"))
            for path in sorted(self.products_dir.glob("*.json"))
        ]

    def write_product(self, product: Product) -> None:
        atomic_write(self.product_path(product.id), canonical_json(product))

    def write_products(self, products: Iterable[Product]) -> None:
        for product in sorted(products, key=lambda item: item.id):
            self.write_product(product)

    @contextmanager
    def writer_lock(self) -> Iterator[None]:
        lock_path = self.root / ".staging" / "catalog-writer.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+b") as lock:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK}:
                    raise RuntimeError("another process is updating this catalog") from error
                raise
            yield

    def promote_from(
        self,
        staged: Catalog,
        product_ids: set[str],
        *,
        copy_blobs: bool = True,
        write_products: bool = True,
    ) -> bool:
        changed = False
        if copy_blobs:
            blobs = {
                asset.blob_path: asset.sha256
                for product_id in product_ids
                for asset in staged.load_product(product_id).assets
                if asset.blob_path and asset.sha256
            }
            for relative, digest in sorted(blobs.items()):
                source = staged.root / relative
                destination = self.root / relative
                # The staged snapshot has already been validated. Files that are
                # still hard-linked to it do not need a second copy or hash.
                if not destination.is_file() or not destination.samefile(source):
                    copy_verified_blob(source, destination, digest)
                    changed = True
        if write_products:
            for product_id in sorted(product_ids):
                source = staged.product_path(product_id)
                destination = self.product_path(product_id)
                content = source.read_bytes()
                if not destination.is_file() or destination.read_bytes() != content:
                    atomic_write(destination, content)
                    changed = True
        return changed

    def blob_path(self, sha256: str, suffix: str) -> Path:
        normalized_suffix = suffix.lower() if suffix.startswith(".") else f".{suffix.lower()}"
        return self.blobs_dir / sha256[:2] / f"{sha256}{normalized_suffix}"
