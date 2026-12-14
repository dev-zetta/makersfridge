# Maker's Fridge — Agent Guide

Maker's Fridge (`makersfridge`) is a supplier-neutral offline hardware catalog, workshop inventory, persistent CAD model library, and build tracker. Older commits, historical receipts, and some checkouts use the earlier name **Maker's Supply Archive** (`makers-supply` / `mw_warehouse`).

For architectural rationale, historical release decisions, CAD integration lessons, and SkillSpector audit history, read [`docs/project-memory.md`](docs/project-memory.md).

## Repository map

- `data/products/*.json` — Authoritative product records (stable IDs, variants, regional offers, specifications, measurements, asset provenance, and `rights_status`).
- `data/blobs/sha256/` — Deduplicated binary models, archives, documents, and images tracked via Git LFS.
- `src/makersfridge/` — Core archive CLI, supplier sync, validation, SQLite builder, custom catalog bundler, and vendor pack builder.
- `apps/catalog-web/` — FastAPI + TypeScript/Three.js visual catalog, private parts lists, durable build progress, custom/vendor catalog management, Model Library, and project ZIP exports.
- `apps/catalog-desktop/` — Login-free Electron desktop shell wrapping the bundled Python service.
- `skills/makersfridge-cad/` — Portable Agent Skills package for offline catalog lookup, official vendor pack fetching, verified CAD reference export, and Model Library draft imports. Automatically exposed to workspace agents via `.agents/skills.json`.
- `skills/makersfridge-blender/` — Organic modeling and printable mesh checks using a dedicated Blender MCP session. Keep editable scenes in the design project and export only the authored part to the Model Library.
- `integrations/cad/` & `integrations/chili3d/` — Developer-run CAD examples (Chili3D, SolidCraft, Extrudo) and the optional AGPL-3.0 Chili3D byte-export patch (`integrations/chili3d/export-data.patch`).

## Portable multi-machine setup

1. **Bootstrap a checkout** (Ubuntu, Debian, Arch, Fedora):
   ```bash
   ./setup.sh                  # full setup + ~4.1 GiB Git LFS archive
   ./setup.sh --skip-lfs-pull  # lean metadata-only checkout
   ```
   On a lean metadata-only checkout, run `uv run makersfridge fetch-images` if you want cover/gallery images without pulling all CAD blobs, or let the desktop app / `makersfridge-cad` fetch official vendor packs on demand.
2. **Sync dependencies after pulling**:
   ```bash
   uv sync --all-packages --extra dev
   ```
3. **Agent skill availability**:
   - Workspace sessions discover `makersfridge-cad` and `makersfridge-blender` through `.agents/skills.json`.
   - For other repositories, build and scan each desired skill per [`skills/README.md`](skills/README.md), then install its folder into `~/.agents/skills/` (or `~/.claude/skills/`).
4. **Optional local Chili3D MCP bridge**: Follow [`integrations/chili3d/README.md`](integrations/chili3d/README.md) on each machine where live Chili3D MCP modeling is needed.
5. **Optional Blender MCP**: Follow [`integrations/cad/blender.md`](integrations/cad/blender.md) to set up the local bridge and test it with the EA028 bearing example. Pin calls to the dedicated instance and preserve other open scenes.

## Validation and testing rules

- **Run the two Python test suites separately** (a single combined `pytest` invocation fails on duplicate `test_cli` / `test_suppliers` module basenames, and root `pytest` collects only `tests/`):
  ```bash
  uv run pytest tests
  uv run pytest apps/catalog-web/tests
  ```
- **Static checks and catalog validation**:
  ```bash
  uv run ruff check src apps skills integrations scripts tests
  uv run mypy
  uv run makersfridge validate                 # or --no-check-blobs without LFS blobs
  ```
- **Commit hygiene**: Keep code/collector changes, skill packaging updates, and generated catalog data in separate commits. Never commit credentials, `.staging/`, `.state/`, `dist/`, `.codex-attachments/`, or generated `.sqlite` files. Preserve any untracked local review directories under `reports/`.

## Catalog, CAD, and release invariants

- **Stable product identities**: Never drop existing product IDs. Both `sync` and `build-db` reject snapshots missing previously tracked product IDs; retired offers transition to unlisted/inactive while preserving saved-list references. Legacy `MAKERS_SUPPLY_*` environment variables and desktop profiles remain supported alongside `MAKERSFRIDGE_*`.
- **Dimensions, variants, and BOM quantities**: Empty normalized `measurements` does not mean zero — check `specifications` and `source_tables`, and keep official, CAD-derived, user-measured, and assumed dimensions distinct. Distinguish physical part count from purchasable pack count (`box_contents`). Verify variant-specific vs family-shared CAD models by explicit asset ID, SHA-256, and imported solid geometry.
- **Licensing and rights**: MIT covers original repository code, docs, and both Maker's Fridge skills. Third-party catalog models, manuals, images, and metadata retain their recorded `rights_status` (including `unknown`). `integrations/chili3d/export-data.patch` is AGPL-3.0.
- **Desktop builds and E2E**: `scripts/build-standalone.py` requires a non-existent output directory and matching `--revision`. Electron `43.8.7` is pinned for SwANGLE software-graphics compatibility on Intel/headless runners. Always run packaged desktop tests (`E2E_DESKTOP_EXECUTABLE=... E2E_DESKTOP_SOFTWARE_GPU=1 npm run test:desktop` in `apps/catalog-web/frontend`) against isolated disposable state, never the user's real profile.
- **Release discipline**: Desktop releases are draft-first (`RELEASE.md`). Look up unpublished GitHub drafts via authenticated paginated release listings (`scripts/prepare-draft.py`), never `/releases/tags/<tag>` (which 404s on drafts). Standalone skill releases use non-latest tags (`--latest=false`) so desktop `releases/latest` is preserved. App-only releases may reuse an unchanged verified catalog (`catalog_reuse_from`); catalog changes require a fresh eight-region scan.

## Agent skill security checks

Use NVIDIA SkillSpector across machines before installing, updating, or publishing an agent skill, and before using a skill version that has no applicable scan. Scan each skill source directory and its exact distributable ZIP in `dist/agent-skills/`, including scripts and references, and re-scan after any change.

```bash
python scripts/build-agent-skills.py
skillspector scan --no-llm --format json --fail-on-incomplete -- skills/makersfridge-cad
skillspector scan --no-llm --format json --fail-on-incomplete -- dist/agent-skills/makersfridge-cad.zip
skillspector scan --no-llm --format json --fail-on-incomplete -- skills/makersfridge-blender
skillspector scan --no-llm --format json --fail-on-incomplete -- dist/agent-skills/makersfridge-blender.zip
```

Verify `execution_successful: true`, `analysis_completeness.status == "complete"`, `risk_assessment.recommendation == "SAFE"`, and inspect all `issues` and `suppressed_count`. Do not add `allowed-tools` preapprovals merely to silence the `LP3` capability advisory; keep normal client approvals intact.

## Storage and SSD conservation

- **Check capacity and reuse immutable inputs**: Estimate peak disk usage before large LFS pulls, standalone desktop builds, or multi-platform packaging runs. Reuse verified local catalogs, blobs, and CAD tool installations read-only rather than duplicating multi-GB trees per test.
- **Avoid write amplification**: Skip overwriting unchanged build/bundle outputs when bytes or digests already match, prune superseded temporary staging outputs promptly, and keep test receipts compact instead of dumping multi-megabyte raw state per iteration.
- **Use copy-on-write and bounded scratch**: Prefer `cp --reflink=auto` (or `COPYFILE_FICLONE`) when writable staging copies are required on CoW filesystems. Keep temporary build caches, unpacked skill ZIPs, and disposable Electron profiles inside run-owned scratch directories (`mkdtemp`) and clean them on exit once verification receipts are saved.
