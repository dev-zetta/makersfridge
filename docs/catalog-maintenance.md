# Maintain the catalog

## Set up a checkout

On Ubuntu, Debian, Arch Linux, or Fedora, run this from the repository root.

```bash
./setup.sh
```

The script installs system prerequisites, Git LFS, `uv`, Python 3.12, and the project
environment. It downloads and validates the LFS archive. It is safe to run again. Use
`--skip-lfs-pull` for a metadata-only checkout, `--runtime-only` to skip development
dependencies, or `--with-docker` to set up Docker for the web app. See `./setup.sh --help`
for options.

After upgrading a checkout from Maker's Supply Archive, run
`uv sync --all-packages --extra dev` for the renamed Python packages and commands. Reinstall
the `makersfridge-cad` folder if you use an installed [CAD skill](../skills/README.md).
Existing `MAKERS_SUPPLY_*` web settings remain accepted, with `MAKERSFRIDGE_*` taking
precedence. The Docker launcher can reuse an existing default state volume and container.
See the [web app guide](../apps/catalog-web/README.md#backup-restore-and-upgrades) for
backup and rollback.

## Refresh and export data

The default `sync` refreshes Bambu's regional catalog. This example checks US metadata,
validates the checkout, builds SQLite, and exports one product's files. The full validation
and export steps expect the LFS snapshot to be present.

```bash
uv run makersfridge sync --metadata-only --region us
uv run makersfridge validate
uv run makersfridge build-db
uv run makersfridge materialize ia005-power-distribution-board-pdb-4-channels --output ./export
```

Synchronization stages changes in `.staging/` and promotes validated results. Use `--resume`
to keep verified pages and partial downloads from a matching interrupted run. A completed
run starts a fresh scan. Use `--dry-run` to keep tracked data intact or `--max-products` to
limit a smoke test. Run `uv run makersfridge --help` for command details.

Run a complete eight-region refresh before relying on regional subtotals. Prices retain
their source currencies. Subtotals exclude shipping and taxes and do not convert currencies.
The app excludes legacy offers with region/currency mismatches.

```bash
uv run makersfridge sync --metadata-only --resume
uv run makersfridge validate --no-check-blobs
uv run makersfridge build-db
```

## Product retention

A complete Bambu scan marks a regional offer unlisted after two consecutive successful
scans miss it. A product with no remaining listed offers becomes inactive. Its ID,
metadata, and archived assets remain in the catalog and in rebuilt SQLite databases.
Use **Lifecycle → Unlisted products** or **All products** to find it in the web app.
Switch to **All / Global** to search across storefronts.

Sync rejects snapshots that lose existing product IDs. A database rebuild also refuses
to replace an existing catalog when its canonical JSON is missing previous product IDs.

## Package a custom catalog

Use the same [product schema](../src/makersfridge/models.py) for imported products
as for the built-in catalog. Place one record per product under `data/products/`
and keep included files under `data/blobs/sha256/` with their size and SHA-256
recorded in the product metadata. A product can also have source links and no bundled files.

Run this from the repository root with a source directory containing your records:

```bash
uv run makersfridge pack-catalog --root ./workshop-source \
  --id workshop-parts --name 'Workshop parts' --output ./workshop-parts.zip
```

Repeat `--product-id` to package a subset. Include any products referenced by a
kit's included-item links. The resulting ZIP has a `manifest.json` with
`schema_version`, `id`, and `name`, records at `products/<product-id>.json`,
and any referenced files under `blobs/sha256/`.

The bundle can include STEP, STP, STL, and 3MF models and JPEG, PNG, GIF, or WebP
images. Files are limited to 32 MiB each. For PDFs or vendor download archives,
retain the source link and omit the local blob metadata. [Import into the app](../apps/catalog-web/README.md#custom-catalogs)

For a CAD model of physical hardware, include a clear product photo for the exact board or
part in the same record as the CAD asset. Use a manufacturer or retailer image, preserve its
original URL and recorded terms, and identify the CAD file as a separate mechanical reference.
If the exact manufacturer is unknown, describe a matching variant photo as representative.

## Publish a vendor catalog update

Build packs from the reviewed, materialized snapshot. The official GitHub repository
publishes vendor metadata ZIPs and optional offline asset ZIPs. Each vendor starts at
Version 1 and advances independently when its catalog content changes. The numbered
registry carries a changelog for every vendor, with the newest version first.
Only assets with recorded redistribution terms are included as files.

```bash
uv run python scripts/build-vendor-packs.py --root . --output ./dist/vendor-packs \
  --repo dev-zetta/makersfridge-catalogs --tag catalogs-YYYY-MM-DD \
  --previous-registry ./vendor-registry-v2.json
```

Pass the current published `vendor-registry-v2.json` as the baseline for each update so
version numbers and changelogs carry forward. For the first numbered release, use the
original `vendor-registry.json`. Pass `--supplier <supplier-id>` to update one vendor, or
repeat it to select several. Unchanged catalogs keep their version and pack URLs. Keep
product IDs stable so saved lists can resolve the same products after updates.

Attach both generated registries and any new ZIPs to a draft at the specified tag. The original
registry serves older app and CAD skill releases. Compare the uploaded
asset sizes and SHA-256 digests with the local files, then publish the release as latest.
The app reads the latest registry when Settings checks for available catalogs. Earlier pack
releases remain available for the registry entries that still reference them.
[Official vendor catalog releases](https://github.com/dev-zetta/makersfridge-catalogs/releases)

## Import reviewed supplier records

Choose suppliers explicitly, then rebuild the read-only catalog database. Omit `--region`
for supplier-only imports.

```bash
uv run makersfridge sync --supplier bigtreetech --supplier biqu --resume
uv run makersfridge sync --supplier waveshare --resume
uv run makersfridge sync --supplier raspberry-pi --supplier espressif --resume
uv run makersfridge sync --supplier noctua --supplier freecad-library --supplier generic-pc --resume
uv run makersfridge sync --supplier openbuilds --resume
uv run makersfridge build-db
```

`--supplier all` includes Bambu and the other suppliers. Use `--metadata-only` for metadata
and download links, `--dry-run` to review changes, or `--product-id btt-skr-mini-e3-v3-0`
with its supplier for a focused import. Completed imports fetch fresh metadata and reuse
archived CAD. Use `--refresh-assets` to recheck mutable download URLs and replace extracted
members. It requires binary downloads.

Imports change only the selected product records and preserve stable IDs and saved
references. An incomplete or failed import does not retire supplier products. Bambu
reconciliation and backfills stay scoped to its own records. See
[catalog coverage and sources](catalog-sources.md) for reference scope and provenance.

## Include a submitted model in a release

The Model Library can export a release submission ZIP. A contributor shares the ZIP with
a maintainer along with the author attribution, a public source URL, and the license or
permission covering redistribution of that exact CAD file. Publishing in an installation's
Model Library makes the model available there. Release submissions go through catalog review.

Review the model, public attribution, source, and redistribution terms before importing it
from the repository root.

```bash
uv run makersfridge import-model-submission ./submission.zip \
  --author 'Model author' \
  --source-url https://example.org/model \
  --license-url https://example.org/model/license
uv run makersfridge validate
uv run makersfridge lfs-preflight
uv run makersfridge build-db
```

The command records the source, license, author, and SHA-256 with a stable product ID. Include
the reported product JSON and Git LFS blob in the catalog pull request. Future release packs
built from the merged catalog include both. Follow the [release acceptance steps](../RELEASE.md#acceptance-and-provenance)
when assembling a release.

## Repair the archive from cached pages

- `uv run makersfridge backfill-metadata` reparses the canonical cached storefront page for
  each product. It recovers overview text, specification tables, package contents, and
  reviewed categories without new network requests. Use `--check` to preview changes in CI
  or before promotion.
- `uv run makersfridge backfill-assets` audits cached pages in `.staging/pages` for missed
  CAD archives, direct models, PDFs, and other files. Review the discovery results, then run
  `uv run makersfridge backfill-assets --download --resume` to archive them through the
  validated pipeline. It does not refetch the cached storefront page or bypass current
  `robots.txt` restrictions.
- Either backfill accepts `--product-id <stable-id>` for a focused repair.
- `uv run makersfridge process-images` backfills derived 800×800 images. Binary
  synchronization produces them automatically. Processing preserves originals, removes the
  known dark title bar only after detecting its border transition, and uses
  aspect-preserving resize and centered padding. The metadata records dimensions, crop
  height, algorithm version, parent asset, and source hash.

## Files and validation

| Path | Purpose |
| --- | --- |
| `data/products/*.json` | Authoritative, stable product records |
| `data/blobs/sha256/` | Deduplicated files tracked by Git LFS |
| `data/runs/latest.json` | Manifest of the latest material update |
| [`reports/latest.md`](../reports/latest.md) | Human-readable update report |
| [`config/aliases.json`](../config/aliases.json) | Reviewed cross-region identity overrides |
| [`config/categories.json`](../config/categories.json) and [`config/catalog_overrides.json`](../config/catalog_overrides.json) | Category rules and per-product overrides |
| [`apps/catalog-web/`](../apps/catalog-web/) | Web catalog and private parts-list service |

Build SQLite reproducibly from the JSON. Releases include the database, and routine catalog
updates do not commit a generated copy. Web and desktop apps keep saved user data in a
separate database.

Install and initialize Git LFS before binary synchronization. The default preflight budget
is 5 GiB total and 500 MiB per file.

```bash
git lfs install
uv run makersfridge lfs-preflight
```

Review the update report, preflight result, and the account's LFS storage and bandwidth
quota before merging automated updates.

The archive client checks `robots.txt` and starts requests to a host at least two seconds
apart plus up to one second of jitter by default. It honors stricter source rates, including
Waveshare's one request per minute. Retries back off exponentially and honor `Retry-After`.
Every redirect must stay on a reviewed HTTPS host and resolve to public addresses. If a
supplier changes its download host, review the new destination before extending the supplier
source configuration. A partial download resumes only when the server confirms the same strong
ETag and the expected remaining bytes. Downloads are checked against hashes and MIME signatures.
ZIP extraction limits file sizes and compression ratios and checks for symlinks and path
traversal. RAR and 7z files are kept as archives. A Bambu record is retired only after it is
missing from every successfully checked region twice.

When a source exceeds safety or LFS budgets, its metadata keeps a `rejection_reason` and no
blob. For raster files with incorrect declared types, preserve the official filename and
declared type in metadata and use the detected type for storage. Reject type mismatches in
archives, models, and documents. See the [third-party notices](../NOTICE.md) and
[mirror distribution policy](../RELEASE.md#public-mirror-distribution-policy) for rights
handling.

## Build and publish

Use the [contributor guide](../CONTRIBUTING.md) for Python validation, the
[web app guide](../apps/catalog-web/README.md#frontend-development-and-tests) for the
frontend, and the [release guide](../RELEASE.md#acceptance-and-provenance) for acceptance
checks. Node.js 22 is needed to rebuild the frontend or run its browser tests. The committed
frontend bundle runs without it.

The [standalone builder](../apps/catalog-web/README.md#portable-standalone-build) bundles
the app and data by default. `--no-archive` leaves only the unpacked app in
`dist/standalone/`. To build a split release, pass `--layout split` to the app builder and
generate matching shared data packs with the following command.

```bash
uv run python scripts/build-data-packs.py --revision "$(git rev-parse HEAD)"
```

The built app and its data must use the same revision. Each shared pack is at most
1,800,000,000 bytes. Local bundled builds keep `catalog.sqlite` and `assets/` together with
the app.

The reusable test workflow covers both Python suites, browser tests, lint and type checks,
full catalog validation, LFS preflight, and container startup, backup, and restore. The
candidate workflow tests four app targets against a shared snapshot and attaches checksums
and evidence to an unpublished draft. Publication is a separate maintainer action.
Run **Refresh catalog manually** in GitHub Actions when you want to update the catalog.
It opens an update pull request from `automation/catalog-sync` for review. App releases
can reuse an unchanged, [previously verified catalog](../RELEASE.md#reuse-an-unchanged-catalog).
