#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from makersfridge.release import PACK_LIMIT
from makersfridge.storage import Catalog, atomic_write
from makersfridge.vendor_packs import (
    DEFAULT_REPOSITORY,
    REGISTRY_NAME,
    VendorRegistry,
    build_vendor_packs,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build an independently versioned vendor release")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path, default=Path("dist/vendor-packs"))
    parser.add_argument("--repo", default=DEFAULT_REPOSITORY)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--supplier", action="append", dest="suppliers")
    parser.add_argument("--previous-registry", type=Path)
    parser.add_argument("--max-pack-bytes", type=int, default=PACK_LIMIT)
    args = parser.parse_args()
    previous = (
        VendorRegistry.model_validate_json(args.previous_registry.read_bytes())
        if args.previous_registry else None
    )
    registry = build_vendor_packs(
        Catalog(args.root.resolve()), args.output.resolve(), repository=args.repo,
        tag=args.tag, supplier_ids=args.suppliers, max_pack_bytes=args.max_pack_bytes,
    )
    if previous is not None:
        vendors = {entry.id: entry for entry in previous.vendors}
        vendors.update((entry.id, entry) for entry in registry.vendors)
        merged = VendorRegistry(vendors=[vendors[key] for key in sorted(vendors)])
        atomic_write(args.output / REGISTRY_NAME, merged.model_dump_json(indent=2) + "\n")
    print(f"Built {len(registry.vendors)} vendor catalog(s) in {args.output}")


if __name__ == "__main__":
    main()
