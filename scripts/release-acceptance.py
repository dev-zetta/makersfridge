#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
from pathlib import Path

from makersfridge.published_catalog import published_catalog_acceptance
from makersfridge.release_evidence import record_acceptance, verify_acceptance
from makersfridge.storage import Catalog, atomic_write, canonical_json
from makersfridge.validation import validate_catalog


def main() -> None:
    parser = argparse.ArgumentParser(description="Record or verify catalog release acceptance")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--reviewed-live-changes",
        type=Path,
        help="Explicitly accept documented live commerce changes using a sibling review receipt",
    )
    parser.add_argument("--reuse-from", help="Reuse an unchanged catalog from a published tag")
    args = parser.parse_args()
    root = args.root.resolve()
    output = (args.output or Path("reports/release-validation.json")).resolve()
    if args.reuse_from is not None:
        if args.check or args.reviewed_live_changes is not None or args.output is None:
            parser.error("--reuse-from needs an explicit --output without --check or review flags")
        proof = published_catalog_acceptance(root, os.environ["GITHUB_REPOSITORY"], args.reuse_from)
        if issues := validate_catalog(Catalog(root)):
            raise ValueError(f"archive validation failed: {issues[:5]}")
        atomic_write(output, canonical_json(proof))
        print(f"recorded reuse of the published {args.reuse_from} catalog")
        return
    if args.check:
        if args.reviewed_live_changes is not None:
            parser.error("--check reads the acceptance policy from the recorded receipt")
        verify_acceptance(root, output)
    else:
        record_acceptance(root, output, reviewed_changes=args.reviewed_live_changes)
    print("release acceptance verified" if args.check else "release acceptance recorded")


if __name__ == "__main__":
    main()
