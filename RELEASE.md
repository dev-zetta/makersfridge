# Maker's Fridge v1.6.0

The desktop and web apps now support custom product catalogs. Upload a catalog ZIP
up to 64 MiB or import it from a direct public HTTPS link. Search imported products
alongside the built-in catalog, save them to private parts lists, and include their
CAD files and images in project ZIP exports.

Use `makersfridge pack-catalog` to build a bundle from product JSON and optional
assets. Reimport a bundle with the same catalog and product IDs to refresh it and
preserve references from saved lists. Your imported catalogs and assets stay with
the app profile when you replace the app and shared offline data packs.

## Catalog and compatibility

Version 1.4.0 expanded the catalog to 451 products, adding BIGTREETECH, BIQU, Waveshare,
Raspberry Pi, Espressif, Noctua, OpenBuilds, and other part sources. The catalog
covers PC and NAS builds, linear motion, panel controls, power, sensors,
enclosure hardware, and robotics. Supplier filters work alongside category
and region filters.

Closing the desktop window waits for the local catalog service to exit, including
after project export. The app stops a stalled service after five seconds so it
can finish quitting.

The project now uses `makersfridge` for packages, commands, and build artifacts.
The app discovers existing Maker's Supply Archive profiles during upgrade. Earlier
versions are available on the [GitHub releases page](https://github.com/dev-zetta/makersfridge/releases).

The bundled Maker's Fridge CAD skill v1.5.0 imports models into the running app with
a one-time code. Offline JSON and SQLite lookup and verified CAD reference export
remain available. Extract the complete skill folder into the agent's skill directory.
The helper requires Python 3.10+.
[CAD skill download and review instructions](skills/README.md)
The repository's `integrations/cad/cad-tools.md` describes the developer-run Chili3D,
Extrudo, and SolidCraft examples. The separate Chili3D app patch is AGPL-3.0,
with its license in `integrations/chili3d/`.

## Downloads and installation

Choose one app archive: Linux x64, Windows x64, macOS Intel, or macOS Apple Silicon.
Download **every** `makersfridge-data-1.6.0-*.zip` pack from the same release. Verify
`SHA256SUMS.txt`, then extract the app and every data ZIP into one directory. These
archives contain matching root-relative paths; no file joining is needed. On Windows
prefer a short directory such as `C:\MakersFridge` to avoid legacy path limits.

The directory must contain the app executable (or macOS `.app`), `catalog.sqlite`,
`catalog-manifest.json`, and `assets/`. Launch the application normally. No Python,
Node.js, Docker, account, or network connection is required. Missing or mismatched data
produces an actionable installation error. Startup checks the app/data build identity
and hashes every payload file; allow up to two minutes on slower storage. Do not mix
app/data from different releases.

These builds have no trusted publisher signature or notarization. Expect the OS's
normal unknown-publisher prompt. Verify the source and checksums; do not disable
system security globally. Signing and notarization are deferred.

## Upgrade and recovery

Extract each release into a fresh directory and retain the previous app/data until
verified. Custom catalogs, models, lists, and the local secret remain in the existing
OS user-data directory. The migration adds custom catalog tables and preserves
existing accounts, models, and lists. Close the app before backing up or restoring
the user-data directory.

Hosted deployments must follow the online SQLite backup and paired image/state
rollback instructions in `apps/catalog-web/README.md`. Release validation tests
container startup, online state backup, and restoration into a stopped service.

## Acceptance and provenance

The candidate workflow validates one immutable commit, builds shared data once, and
checks all four delivered app archives using isolated state. Acceptance covers offline
launch, search, STL/3MF previews, Unicode exports, list and model persistence,
custom catalog import and persistence, and sidecar shutdown.
`RELEASE-EVIDENCE.json` identifies the tested app hashes, snapshot, and validation run.
Screenshots and platform receipts are included in `platform-evidence.tar.gz`.
The GPU-less Linux and Intel macOS CI runners use Chromium's explicit SwANGLE graphics driver.
The smoke test keeps the renderer sandbox enabled and rejects GPU-sandbox-disabling
and unsafe software-fallback flags;
this is functional graphics validation, not a hardware performance benchmark.
Electron 43.8.7 is pinned because the required Intel runner can initialize its
software renderer; the tested 44/45 runtimes could not. Track its maintenance window
in the [Electron support schedule](https://releases.electronjs.org/schedule).

`reports/release-validation.json` records the acceptance policy and a fresh complete
eight-region binary scan plus full blob validation for the exact snapshot, within
seven days of assembly. The default policy requires an unchanged repeat.

The historical v1.3.0 acceptance reused the v1.1.0 catalog and its approved
commerce-change review. Its original evidence remains attached to that release.

Both policies require complete successful scans and all validation/platform checks.
Failed scans, tests, or packaging checks block draft creation. Unexecuted checks remain
pending. The workflow creates a **draft only**; publication is a separate maintainer action.

After reviewing source changes, prepare the snapshot:

```bash
uv run makersfridge sync --resume
uv run makersfridge validate
uv run makersfridge lfs-preflight
uv run makersfridge build-db
uv run makersfridge sync --resume
uv run python scripts/release-acceptance.py
```

A completed run starts a new scan even with `--resume`; only matching interrupted runs
reuse verified pages. If the repeat contains real changes, review them and obtain an
unchanged complete repeat before recording acceptance under the default policy.
If the maintainer explicitly approves a reviewed set of live commerce changes, record it with:

```bash
uv run python scripts/release-acceptance.py --reviewed-live-changes reports/release-1.1.0-fifth-sync-2026-11-10.json
```

Reviewed mode requires a sibling review receipt for the same snapshot, verified blobs
and database, unchanged assets, and explicit inventory/price/title deltas. Structural
catalog changes cannot use this exception. Commit generated data and its acceptance
separately from source changes.

Push the reviewed commit and run **Prepare unpublished release candidate**, version
`1.6.0`, on that commit. Reruns may update the same draft only; they cannot replace a
published release or reuse the version for a different commit. **Build and test
standalone apps** can validate portable artifacts without creating any release.
Before publishing, run the [SkillSpector review](skills/README.md#skillspector-review)
on the skill ZIP downloaded from the draft. Record the ZIP's SHA-256 with the
review result so it can be matched to the published asset.

Weekly catalog updates remain pull requests. Dispatch **Test** on the update branch
to run full validation before merging; weekly sync also runs both Python suites.

## Public mirror distribution policy

The maintainer selected a public Git LFS mirror plus shared release data packs. This
distribution decision does not establish a third-party license. Preserve source URLs,
original names, hashes, retrieval dates, and explicit rejection records. Asset
`rights_status` remains `unknown` unless an affirmative license is recorded.

MIT covers the project's original software and documentation. Third-party images,
models, manuals, product metadata, and trademarks remain subject to their respective
rights. The non-affiliation and takedown terms in `NOTICE.md` apply to the LFS mirror
and release packs. No asset has been relabeled as MIT-licensed.
