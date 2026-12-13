#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from pydantic import TypeAdapter

from makersfridge.release import PACK_LIMIT
from makersfridge.storage import Catalog
from makersfridge.vendor_packs import (
    DEFAULT_REPOSITORY,
    NumberedVendorRegistry,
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
    parser.add_argument(
        "--previous-registry", type=Path,
        help="Latest published numbered registry, or the legacy registry for the first numbering",
    )
    parser.add_argument("--max-pack-bytes", type=int, default=PACK_LIMIT)
    args = parser.parse_args()
    previous = (
        TypeAdapter(VendorRegistry | NumberedVendorRegistry).validate_json(
            args.previous_registry.read_bytes()
        )
        if args.previous_registry else None
    )
    registry = build_vendor_packs(
        Catalog(args.root.resolve()), args.output.resolve(), repository=args.repo,
        tag=args.tag, supplier_ids=args.suppliers, max_pack_bytes=args.max_pack_bytes,
        previous_registry=previous,
    )
    print(f"Prepared {len(registry.vendors)} vendor catalogs in {args.output}")


if __name__ == "__main__":
    main()
