# Maker's Fridge v1.8.0

Open **Projects** to plan a build with a new or existing parts list. Save a description,
printer, material, reference links, and private notes. Sharing the list keeps project
details private. Deleting a project leaves the list and its build progress intact.

Create a parts list with just a name. Mix offers from different stores and choose the
price source for each item or batch. Existing lists keep their saved prices. Exports
include the price source for each line.

Official vendor catalogs now have simple version numbers and individual changelogs.
The app and CAD skill still verify downloaded files by their checksums and reuse
matching downloads.

The desktop catalog displays product photos from reviewed vendor sources on cards and
in product galleries. After a successful load, the preview stays in the app profile and
works offline. Photos included in offline packs or stored with a catalog load locally.

Choose vendor catalogs when the desktop app first opens, or skip setup and manage them
later in **Settings → Catalogs**. Downloads run in the background. Install, update, and
hide vendors independently, and download optional files for offline use where available.
Existing saved-list references continue to work when their vendor is hidden.

The official registry points to checksummed packs for 21 vendors. Vendor metadata and
downloadable files are released separately from the desktop app. Files without recorded
redistribution grants remain linked to their original sources.
[Official vendor catalogs](https://github.com/dev-zetta/makersfridge-catalogs/releases)

The CAD skill can fetch official vendor catalogs and available offline files into an agent
cache when a local reference is missing. The existing search, inspection, and verified export
commands work against the fetched catalog. The skill also imports user-selected models into
the running app with a one-time code.
[CAD skill download and review instructions](skills/README.md)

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

Extract the complete CAD skill folder into the agent's skill directory. The helper
requires Python 3.10+.
The repository's `integrations/cad/cad-tools.md` describes the developer-run Chili3D,
Extrudo, and SolidCraft examples. The separate Chili3D app patch is AGPL-3.0,
with its license in `integrations/chili3d/`.

## Downloads and installation

Choose the app archive for Linux x64, Windows x64, macOS Intel, or macOS Apple Silicon.
Verify it against `SHA256SUMS.txt`, extract it, and launch the app. You can start offline
and choose vendors later. The desktop app needs no Python, Node.js, Docker, or account.

For a complete offline catalog, download every `makersfridge-data-1.8.0-*.zip` pack and
extract them beside the app. Keep the packs together so `catalog.sqlite`,
`catalog-manifest.json`, and `assets/` resolve from that directory. On Windows prefer a
short path such as `C:\MakersFridge`. Startup verifies the archived files and can take up
to two minutes on slower storage.

These builds have no trusted publisher signature or notarization. Expect the OS's
normal unknown-publisher prompt. Verify the source and checksums; do not disable
system security globally. Signing and notarization are deferred.

## Upgrade and recovery

Extract each release into a fresh directory and retain the previous app/data until
verified. Custom catalogs, models, lists, vendor installs, and the local secret use the
existing OS user-data directory. Close the app before backing up or restoring the whole
profile so the backup includes optional vendor files as well as the database.

Hosted deployments must follow the online SQLite backup and paired image/state
rollback instructions in `apps/catalog-web/README.md`. Release validation tests
container startup, online state backup, and restoration into a stopped service.

## Acceptance and provenance

The candidate workflow validates one immutable commit, builds shared data once, and
checks all four delivered app archives using isolated state. Acceptance covers app-only
startup, full offline launch, search, STL/3MF previews, Unicode exports, list and model persistence,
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

The workflow creates a **draft only**. All release candidates verify the catalog files,
rebuild SQLite and matching data packs, and test the four desktop packages. Publication
is a separate maintainer action.

### Reuse an unchanged catalog

For an app-only release, set `catalog_reuse_from` when dispatching **Prepare
unpublished release candidate**. Supply the earlier stable release tag that verified
the catalog with a complete scan. The workflow compares the current snapshot with
that release's tag, manifest, original scan evidence, and checksummed build records.
The draft records the source release and original scan date. Any change to the catalog
source files requires fresh acceptance. For v1.8.0 the original scan evidence comes from `v1.5.0`.

### Accept a refreshed catalog

`reports/release-validation.json` records a successful eight-region binary scan and
full blob validation of the exact snapshot. For a refreshed catalog the scan and
verification must be within seven days of assembly. The default policy requires an
unchanged repeat.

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
`1.8.0`, on that commit. Rerun the same tag on the same commit to update its draft.
Use a new version for a different commit or a new release. **Build and test
standalone apps** can validate portable artifacts without creating any release.
Before publishing, run the [SkillSpector review](skills/README.md#skillspector-review)
on the skill ZIP downloaded from the draft. Record the ZIP's SHA-256 with the
review result so it can be matched to the published asset.

Refresh the catalog on demand, locally or through **Refresh catalog manually** in
GitHub Actions. Review the catalog pull request and dispatch **Test** on its branch
for full validation before merging.

## Public mirror distribution policy

The maintainer selected a public Git LFS mirror plus shared release data packs. This
distribution decision does not establish a third-party license. Preserve source URLs,
original names, hashes, retrieval dates, and explicit rejection records. Asset
`rights_status` remains `unknown` unless an affirmative license is recorded.

MIT covers the project's original software and documentation. Third-party images,
models, manuals, product metadata, and trademarks remain subject to their respective
rights. The non-affiliation and takedown terms in `NOTICE.md` apply to the LFS mirror
and release packs. No asset has been relabeled as MIT-licensed.
