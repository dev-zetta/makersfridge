# Project Memory and Decision Log

This document preserves portable institutional memory, architectural decisions, CAD integration findings, and release lessons consolidated across historical development sessions so the project can be maintained seamlessly across machines and AI agents.

## Identity, scope, and catalog evolution

- **Rename and compatibility (`v1.4.0`)**: The project was broadened from a Bambu Lab Maker's Supply mirror (`makers-supply-archive`, local folder `mw_warehouse`) into **Maker's Fridge** (`makersfridge`), a supplier-neutral workshop inventory and offline parts catalog. Packages, CLI entrypoints, desktop executables, Docker configs, and the CAD agent skill moved to `makersfridge`, while preserving existing Bambu product IDs, saved-list links, `MAKERS_SUPPLY_*` environment fallbacks, and legacy desktop profiles on upgrade.
- **Supplier-neutral expansion**: Beyond the 377 original multi-region Bambu products, the catalog expanded to 451 built-in products covering BIGTREETECH, BIQU, Waveshare, Raspberry Pi, Espressif, Noctua (60/92/120/140 mm fans; note the 90 mm-class Noctua fan is 92 mm), generic FreeCAD 2.5/3.5-inch drive references, documentation-only generic ATX/SFX PSU entries, and OpenBuilds linear-motion/motor references (explicitly marked legacy or generic where applicable). See `docs/catalog-sources.md` and `docs/*-sources.md`.
- **README and branding**: Keep `README.md` concise and user-focused with downloads and quick capabilities up front; place operational detail in `docs/desktop.md`, `docs/catalog-sources.md`, and `docs/catalog-maintenance.md`. The chosen Maker's Fridge logo emphasizes 3D printing (`apps/catalog-web/src/makersfridge_web/static/makersfridge-logo.png`).
- **Model Library, custom catalogs, and vendor packs (`v1.5.0–v1.7.1`)**:
  - `v1.5.0`: Added a persistent Model Library (STEP/STP/STL/3MF) supporting local publication, release submission ZIP export, and one-time-token draft imports from `makersfridge-cad`.
  - `v1.6.0`: Added custom catalog ZIP / HTTPS imports (`makersfridge pack-catalog`) merged cleanly alongside built-in products in lists and project exports, plus `catalog_reuse_from` for app-only releases.
  - `v1.7.0`: Added first-launch and **Settings → Catalogs** independent vendor catalog management backed by checksummed packs in `dev-zetta/makersfridge-catalogs`, and added `fetch-vendor` to `makersfridge-cad`.
  - `v1.7.1`: Added desktop product photo previews from reviewed vendor sources with offline profile caching.

## CAD skill architecture and SkillSpector audit history

- **Why runnable CAD scripts live in `integrations/cad/` (`makersfridge-cad-v1.4.1`)**:
  - Earlier skill bundles (`makers-supply-cad` v1.2.0/v1.3.0 and the v1.4.0 desktop-bundled `makersfridge-cad.zip`) included runnable Chili3D, SolidCraft, and Extrudo example scripts, subprocess invocations, and (in local checkouts) `__pycache__`/`.pyc` files. NVIDIA SkillSpector v2.13.7 rated those historical bundles `DO_NOT_INSTALL` (91.7%–92.9% coverage, `AE1` incomplete reference inspection, subprocess/scope flags).
  - Remediation narrowed `skills/makersfridge-cad/` to standard-library catalog lookup, verified export (later extended in `v1.5.0`/`v1.7.0` with one-time-token model draft import and official checksummed vendor pack downloads), and CAD handoff documentation. Runnable CAD adapters and examples moved to `integrations/cad/`.
  - `catalog.py` hardened path containment, rejected symlink escapes and non-asset paths, opened SQLite read-only with `PRAGMA trusted_schema=OFF` and `query_only=ON`, validated non-negative integer byte sizes, bounded file copies, and created export outputs exclusively.
  - `scripts/build-agent-skills.py` produces a deterministic ZIP stripping `__pycache__` and `.pyc`/`.pyo` and rejecting symlinks.
- **Interpreting `LP3` in SkillSpector**:
  - Both the `v1.4.1` release (`fe273ffd412ea8e7eed22bce37116372af92822a321e6bbadf154fd86b35084e`) and the `v1.7.0` skill source and ZIP achieve `execution_successful: true`, 100% `complete` analysis coverage, score `7` (`LOW`), and `recommendation: "SAFE"`, with a single `MEDIUM` `LP3` finding noting undeclared tool scope (`env`, `file_read`, `file_write`, `network`).
  - Do **not** add `allowed-tools` to `SKILL.md` to silence `LP3`: in Agent Skills / Claude Code frontmatter, `allowed-tools` grants tool preapprovals rather than acting as a sandbox ceiling. Document the advisory transparently and rely on normal client approvals.

## CAD tool integration lessons

- **Catalog metadata & EA028 benchmark lessons**:
  - Empty normalized `measurements` does not mean dimensions are missing: `ea028-high-performance-bearings` has empty `measurements`, while its `source_tables` establish `8 × 22 × 7 mm` (608ZZ).
  - `EA028` and `EA029` STEP records shared identical bytes (`aeabc6c29cf32455b634f805e92e9f9ffb41d143d911a635c68d0034b7d288cf`) and an internal `EA029` label; always verify variant applicability via explicit asset ID, SHA-256, and imported solid geometry rather than filename or family alone.
  - Distinguish purchasable packs from physical parts in BOMs and regional pricing (e.g., EU variant `48795653767516` sells two EA028 bearings per pack, so a one-bearing housing uses 1 pack with 1 spare).
  - `export` requires an existing parent directory and creates the target `--output` directory exclusively.
- **Chili3D (`0.8.0` + `chili3d-mcp` `0.1.0`)**:
  - Stock Chili3D shape queries ignore visual display transforms; bake reference transforms into copied solids and verify bounding boxes/volumes before and after placement.
  - Stock `export_nodes` triggers a browser download without returning bytes; `integrations/chili3d/export-data.patch` (AGPL-3.0) adds optional `returnData` (`dataBase64`) and fingerprinted bundle filenames so local agents can verify exact STEP and binary STL bytes.
  - Node property queries require `ids` from `get_document_state` (not `id`). Restore node visibility and fit the viewport before capturing verification screenshots.
- **SolidCraft (`0.41.0`)**:
  - Verify world placement of imported STEP components, validate batch operation results explicitly, protect any pre-existing open user design in desktop MCP sessions, and restore baseline parameters after negative-clearance interference checks.
- **Extrudo**:
  - Recompute the parametric graph before inspecting imported solids, account for multi-solid STEP references explicitly, and select only the authored housing body (excluding purchased reference hardware) for manufacturing STL/3MF/STEP exports.

## Desktop architecture and MakerShelf comparison

- **MakerShelf evaluation (`2026-11-13`)**: Hands-on build review of MakerShelf `0.2.9-beta.28` (`db4ffbc6`) showed it focuses on 3D-print workshop/filament/farm management under `AGPL-3.0`, whereas Maker's Fridge is MIT-licensed code managing multi-supplier hardware catalogs, verified CAD references, provenance, and regional pricing. Rather than merging codebases, Maker's Fridge implemented native durable build progress (additive user-state SQLite schema v2) and hash-verified project ZIP exports (`5 GiB` cap, local-only verified assets, provenance/rights manifests, and explicit missing/rejected file records).
- **Desktop lifecycle & graphics**:
  - Closing the desktop app waits up to 5 seconds for the local Python catalog service to exit cleanly (including after large project ZIP exports) before terminating a stalled child process.
  - Electron startup tolerates `ERR_ABORTED` on initial navigation only while the window remains live, preventing false startup failure dialogs on Windows saved-list restarts while still surfacing real load errors.
  - Electron `43.8.7` is pinned because headless Linux and Intel macOS CI runners initialize Chromium SwANGLE software WebGL reliably on 43.8.7 (tested 44/45 builds failed software WebGL init on Intel macOS).

## Testing and release pitfalls to avoid

- **Separate pytest invocations**: Always run `uv run pytest tests` and `uv run pytest apps/catalog-web/tests` as separate commands (`pyproject.toml` scopes root pytest to `tests`, and passing both directories together collides on `test_cli.py` and `test_suppliers.py`).
- **Regional sync & `--resume`**: Scoped regional syncs must preserve offers in unscanned regions and never advance two-scan removal counters. `--resume` reuses cached pages only for matching interrupted runs; a completed run always starts a fresh scan.
- **Draft release lookup**: GitHub's `/releases/tags/<tag>` endpoint returns `404` for unpublished drafts. Use `scripts/prepare-draft.py` (authenticated paginated release enumeration) and verify tag, target commit, draft status, platform receipts, and SHA-256 digests before publishing. If a release workflow fails on a post-upload check, inspect the existing draft before rebuilding.
- **Standalone skill releases**: When publishing an out-of-band CAD skill update (such as `makersfridge-cad-v1.4.1`), publish with `--latest=false` so `releases/latest` continues pointing to the desktop application release.

## Historical provenance

Key milestone receipts tracked in `reports/`:
- `reports/release-1.1.0-publication-2026-11-13.json` — First desktop + split data-pack release (`52dad3c`, reviewed-live-changes exception).
- `reports/release-1.2.0-publication-2026-11-14.json` — Project ZIP exports, durable build progress, portable CAD skill, SolidCraft & Extrudo E2E.
- `reports/release-1.3.0-publication-2026-11-16.json` — Chili3D 0.8.0 integration and local installer (`aa5bb68`).
- `reports/release-1.4.0-publication-2026-11-19.json` — Maker's Fridge rename and 451-product supplier-neutral catalog (`6dc5591`).
- `reports/release-1.4.1-live-availability-2026-12-05.json` — Metadata-only image hydration and catalog retention checks.
- `reports/makersfridge-cad-skillspector-review-2026-12-13.md` — Consolidated SkillSpector static security audit record from `v1.4.1` through `v1.7.0`.
