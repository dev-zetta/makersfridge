# Changelog

## v1.8.1

- Add the optional Blender skill for organic modeling, mesh repair, inspection, and printable exports with a local Blender MCP server.
- Update the CAD skill to hand off verified hardware dimensions to Blender and import exported models into the private Model Library.
- Include a reproducible EA028 bearing housing example with geometry checks and setup instructions.

## v1.8.0

- Create a private maker project with a new or existing parts list. Save a description, notes, printer, material, and reference links alongside build progress.
- Create lists without selecting a region. Mix store offers on one list and include each item's price source in exports.
- Show a version number and changelog for each official vendor catalog. Keep existing installations and verify downloads by their content hashes.
- Update the CAD skill to read the numbered registry and reuse matching verified downloads.

## v1.7.2

- Use copy-on-write reflinks on Linux filesystems that support them when materializing portable catalog assets for standalone builds.
- Add portable cross-agent workspace configuration, multi-machine project guidance, and consolidated SkillSpector audit records.

## v1.7.1

- Show product photo previews from reviewed vendor sources in the desktop catalog and product gallery.
- Cache loaded previews in the desktop profile for offline browsing and prefer bundled files when present.

## v1.7.0

- Start the desktop app with a first-launch vendor picker, and install, update, or hide vendor catalogs in Settings.
- Publish checksummed vendor catalogs independently of app releases, with optional offline files where available.
- Keep downloaded vendors and assets in the desktop profile and preserve existing product IDs and saved-list references.
- Let the CAD skill fetch official vendor catalogs and available offline CAD files when local references are missing.

## v1.6.0

- Import private product catalogs from a ZIP upload or a direct public HTTPS link.
- Browse imported products alongside the built-in catalog and include them in private parts lists and project exports.
- Preserve product IDs and saved references when a custom catalog is reimported or the app is upgraded.
- Add `makersfridge pack-catalog` to package product JSON and verified CAD and image assets.

## v1.5.0

- Add a persistent Model Library to the web and desktop apps for STEP, STP, STL, and 3MF files.
- Publish models within an installation or prepare submission bundles for reviewed inclusion in future releases.
- Import private models with the Maker's Fridge CAD skill and a one-time code.

## v1.4.2

- Add System, Light, and Dark themes to the web and desktop catalog.
- Authenticate the desktop catalog service and upgrade dependencies flagged by security audits.
- Harden sign-in, invitation handling, spreadsheet exports, and supplier downloads.
- Improve sync recovery, catalog pagination, regional variant selection, keyboard focus, and CAD preview cancellation.

## v1.4.1

- Download just the catalog cover and gallery images in a metadata-only checkout
  with `makersfridge fetch-images`.
- Return an unavailable response for Git LFS placeholders instead of serving
  pointer text as a catalog file.
- Preserve unlisted products and reject syncs or database rebuilds that lose product IDs.

## CAD skill v1.4.1

- Harden offline catalog reads and verified exports against unsafe metadata and
  asset paths.
- Publish a smaller skill ZIP reviewed with NVIDIA SkillSpector. The developer
  CAD examples are available under `integrations/cad/`.

## v1.4.0

- Rename the project to Maker's Fridge (`makersfridge`), including the app, Python
  packages, commands, desktop artifacts, Docker configuration, and CAD agent skill.
- Preserve existing desktop profiles, web configuration, sessions, browser selections,
  Docker state, and CAD reference exports across the rename. Source catalog records
  and previously published release assets and evidence retain their original identity.
- Expand the catalog to 451 products with new supplier filters, board and module
  references, PC and NAS components, OpenBuilds motion hardware, and six starter
  categories for electronics and mechanical parts.
- Wait for the local catalog service to exit when closing the desktop app, including
  after a project export. Stop a stalled service after a five-second grace period.
- Recover Bambu Lab discovery from the paginated storefront collection when the
  regional catalog API returns 404. Reject incomplete or inconsistent listings.

This project uses Semantic Versioning beginning with `v1.0.0`. Development before
the first versioned release is summarized below by day from the original commit
history; those commits were consolidated into the `v1.0.0` release commit.

## v1.3.0 - 2026-11-16

- Added Chili3D 0.8.0 catalog skill support, an editable bearing-housing adapter,
  local installation tooling, verified reference placement and interference controls,
  and an optional app patch for returning actual STEP/STL bytes through its MCP bridge.

## v1.2.0 - 2026-11-14

- Added an executed SolidCraft desktop MCP workflow with absolute paths, batch-result
  validation, existing-design protection, baseline restoration and native-window proof.
- Added SolidCraft support to the CAD agent skill, including its built-in MCP and
  vendor skills, native STEP-component handoff, and a released-CLI bearing example.
- Added a portable Maker's Supply CAD agent skill for Codex, Claude Code and other
  Agent Skills clients, with offline JSON/SQLite lookup, verified reference exports,
  provenance and pack-aware BOM guidance, and researched open source CAD integrations.
- Added an executed Extrudo bearing-housing example with embedded STEP references,
  explicit axis/multiple-solid placement, housing-only exports, geometry round trips,
  parameter recomputation and a negative interference control.
- Added project ZIP export from parts lists, including list JSON/CSV, durable build
  progress, product metadata and local files with verified SHA-256 hashes, provenance,
  rights and unavailable-file records. Images are optional.
- Added persistent build status, notes, checklist steps and completed quantities using
  additive user-state schema v2, preserving existing catalog and regional pricing data
  and viewer/editor sharing permissions.

## v1.1.0 - 2026-11-13

- Added the login-free Electron desktop catalog and named portable asset layout.
- Added shared offline ZIP data packs, size caps, SHA-256 manifests, and installation
  diagnostics, retaining the bundled build mode.
- Fixed scoped synchronization losing unscanned regions and canonical content;
  limited scans no longer advance removal counters.
- Scoped resume caches to matching interrupted runs while retaining pages for backfill.
- Fixed Unicode and quoted/control-character list names in CSV/JSON downloads.
- Stabilized tombstone counters and excluded unlisted or unavailable offers from current totals.
- Included web unit tests in CI and gated draft assembly on full validation, fresh
  snapshot acceptance, and packaged-app tests on four desktop targets.
- Pinned a current supported Electron maintenance release with Intel software-graphics compatibility.
- Fixed the 3D viewer's unavailable-WebGL loading state and added a download alternative.
- Preserved regional gallery identifiers when official variant images use different CDN URLs.
- Added explicit snapshot-bound receipts for reviewed live commerce changes, retaining
  the unchanged-repeat default and all scan, packaging, and platform requirements.
- Avoided a fatal startup dialog when early navigation cancels the initial page load.

## v1.0.0 - 2026-08-26

### 2026-08-23 — Archive foundation

- Scaffolded the Python project, canonical catalog schema, validation, and reproducible
  SQLite database builder.
- Added regional storefront discovery and parsing, stable product identities, locale
  handling, incremental reconciliation, resumable synchronization, and update reports.
- Implemented conservative request throttling, retry and robots handling, safe asset
  streaming, signature validation, rejection records, resumable downloads, and hardened
  archive extraction.
- Published the initial multi-region metadata and mirrored-asset snapshots with Git LFS,
  then normalized categories, dimensions, lifecycle data, and variant pricing.
- Added weekly synchronization, validation, release automation, provenance and rights
  documentation, installation guidance, and LFS budget checks.
- Built the authenticated visual catalog, searchable product and asset views, model
  previews, saved parts lists, sharing, regional cost totals, container deployment, and
  web CI.
- Refined metadata-only synchronization, container access to archived assets, Docker
  build context, and the responsive catalog browsing experience.

### 2026-08-24 — Catalog enrichment and workflow

- Added remembered login sessions and a one-command local catalog launcher with
  persistent accounts, lists, and session secrets.
- Added direct product selection for parts lists and normalized deterministic display
  images while preserving source images and primary ordering.
- Introduced kit classification, normalized package contents, and verified links between
  bundles and cataloged components.
- Recovered cached CAD files and documents, grouped downloads by variant, and unified
  commerce details with product galleries.
- Backfilled official descriptions, specification tables, reviewed categories,
  variant-specific contents, related-link names, and component matches.
- Improved external product links, commerce-link normalization, model shading, layout,
  infinite browsing, expandable product details, and variant identifiers.
- Added reviewed package-content overrides, standalone battery contents, and a global
  storefront region switch.

### 2026-08-26 — Portable 1.0 release

- Replaced distro-specific setup instructions with an idempotent bootstrap script for
  Ubuntu, Debian, Arch Linux, and Fedora, including optional Docker installation.
- Added explicit Semantic Versioning across the archive and web packages and established
  this changelog for future releases.
