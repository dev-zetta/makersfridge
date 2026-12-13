# MakerShelf comparison — 13 November 2026

**Recommendation: keep Maker's Supply Archive (now Maker's Fridge) as the catalog and pricing system. Adopt selected workflow ideas through our own implementation, and prototype a file-based integration before considering a shared application. A wholesale codebase merge is not justified by this evaluation.**

MakerShelf would be useful alongside our application for someone managing their own print projects and filament. It does not replace our regional catalog, archived source data, or priced parts lists. Its broad feature list also overstates the reliability of some workflows at the revision tested: BOM edits and printed-file ticks disappeared after reload.

## What was built and checked

| Item | Evidence |
| --- | --- |
| MakerShelf source | [NilsN3DP/makershelf](https://github.com/NilsN3DP/makershelf), fetched `main` at `db4ffbc6d428d74143ce82d1db9d09e6b417e676`, package version `0.2.9-beta.28` |
| Clone | `/tmp/makershelf-review-20261113`; tracked upstream source files were unchanged |
| Our baseline | `main` at `929faebdb5c3cccc0d26d07f927077ce47b6a5ec`, version `1.1.0` |
| Compilation | `npm ci --no-audit --no-fund`, then `npm run build`: production Next.js build and TypeScript passed |
| Unit checks | `node --test $(rg --files src -g '*.test.mjs')`: **50 tests passed**, 0 failed |
| Lint | `npm run lint`: 0 errors, 27 warnings |
| Runtime | Linux, Node `24.14.1`, npm `11.11.0`; MakerShelf production web app using SQLite and filesystem storage, bound to loopback |
| Screenshots | Chromium 147; desktop 1440×1000, mobile 390×844 |
| Our catalog | Existing generated database: 377 records, 365 active, offers from eight regions; no fresh storefront sync performed |

The first build attempt hit a sandbox local-worker-port restriction; the same production build passed outside the sandbox. Separately, the upstream README database setup failed on a nonexistent SQLite database (`prisma/dev.single.db`); copying the supplied `prisma/dev.single.template.db` to `prisma/dev.single.db` and rerunning `npm run db:push` succeeded.

## Comparison

“Observed” means exercised locally; “source” means inspected implementation or configuration without an end-to-end hardware/deployment test.

| Area | MakerShelf | Maker's Supply Archive / Maker's Fridge | Implication |
| --- | --- | --- | --- |
| Main job | Personal/team library of print projects, creators, files and workshop tools (observed) | Versioned official hardware catalog, downloads and purchasing lists | Complementary products |
| Library interface | Dark theme, persistent navigation, image cards, tags, category/creator/list filters (observed) | Product cards, grid/list/compact views, category/availability/asset/price filters and persistent multi-selection (observed/source) | Borrow navigation ideas only if we add project workspaces |
| Regional commerce | No corresponding offers/variants/region/currency model found in the inspected schema | Eight-region offers, variant identifiers, current and saved costs, explicit unknown/unavailable handling (source; EU list observed) | Preserve our model and calculation rules |
| Archival guarantees | Mutable project database and files; checksum field exists (source) | Reviewable canonical JSON, content-addressed assets, source/rights metadata and generated read-only catalog (source) | MakerShelf storage is not an archive replacement |
| Own-file ingestion | Upload and archive/folder indexing interfaces; three STL uploads persisted and rendered (observed) | Official-source ingestion and materialization (later expanded with Model Library in `v1.5.0` and custom catalogs in `v1.6.0`) | Implemented cleanly in `v1.5.0`–`v1.6.0` |
| Project execution | Active projects, steps, printed-file tracking and progress UI (observed) | Parts lists, quantities and notes (durable build progress subsequently added in `v1.2.0`) | High-value concept, but tested persistence was broken upstream |
| BOM | Free-text entries; no catalog-linked variant pricing in the tested screen/source | Catalog-linked quantities and variants, per-currency current/saved totals and CSV/JSON exports | Extend our lists with progress rather than replace them |
| Model preview | Inline Three.js viewer; STL exercised; additional OBJ/3MF/GCODE paths in source | Larger modal Three.js viewer; STL/3MF materials and textures | Keep ours; evaluate extra format support individually |
| Project export | ZIP containing uploaded STL files plus JSON/text metadata (observed) | Combined list, build-progress, metadata, and verified-assets project ZIP adopted in `v1.2.0` | Adopted natively |
| Filament inventory | Spools, remaining weight, low-stock state and project-linked usage; 25 g deduction verified (observed) | No spool inventory | Defer or integrate externally if needed |

## Observed strengths and problems

The strongest working MakerShelf features were project file upload, inline preview, a complete project ZIP, and filament accounting. The exported ZIP contained three STL files plus `project-info.json` and `project-info.txt`. Filament usage reduced a sample spool from 60 g to 35 g on the recorded run. No browser JavaScript exceptions were captured in the completed comparison run.

**Project activity persistence failed.** Adding a BOM row displayed it immediately, but it disappeared after reload (including after waiting 2.2 seconds before reload). Printed-file state similarly displayed 33% progress for one of three files, then returned to unprinted after reload; the server snapshot contained zero printed IDs. In source, `updateProjectActivity` updated React state and a separate effect wrote `MakershelfInfo.json` sidecars without patching the database snapshot restored at startup ([provider implementation](https://github.com/NilsN3DP/makershelf/blob/db4ffbc6d428d74143ce82d1db9d09e6b417e676/src/components/providers/makershelf-provider.tsx#L2531), [snapshot implementation](https://github.com/NilsN3DP/makershelf/blob/db4ffbc6d428d74143ce82d1db9d09e6b417e676/src/lib/server/snapshot.ts)).

**Dependencies needed maintenance before deployment.** On the review date, `npm audit --omit=dev --json` reported 11 affected packages (1 critical, 9 high, 1 moderate), including `next@16.2.3`.

## Merge and licensing decision

| Approach | Recommendation | Reason |
| --- | --- | --- |
| Merge codebases or replace ours with MakerShelf | **Do not pursue** | Different domains and runtimes; regional catalog/pricing semantics would need substantial new work; activity persistence and dependency upkeep needed attention |
| Move our UI into MakerShelf | **Low priority** | Recreates catalog/variant/price interfaces inside a larger project manager without removing our Python ingestion/runtime requirements |
| Reimplement selected workflow features in ours | **Adopted (`v1.2.0`+)** | Preserves archive, provenance, and pricing guarantees while adding project ZIP exports, durable build progress, and Model Library |
| Connect applications through exported files/metadata | **Optional future integration** | Lets each project keep its purpose and license boundary |

MakerShelf uses [AGPLv3](https://github.com/NilsN3DP/makershelf/blob/db4ffbc6d428d74143ce82d1db9d09e6b417e676/LICENSE); our original code uses [MIT](../LICENSE). Copied MakerShelf code cannot become MIT-only code, so workflow features (project ZIP export, durable build progress, dark theme, and Model Library) were independently implemented in Maker's Fridge. Third-party archived photographs, CAD models, and documents retain their recorded provenance and `rights_status`.
