# Maker's Fridge visual catalog

This application is a server-rendered FastAPI browser for the archive. It keeps the
generated catalog SQLite database read-only and stores accounts, sessions, sharing,
parts lists, captured prices, and the model library in a separate writable SQLite database.

## Features and cost semantics

- Search names, IDs, SKUs, part numbers, descriptions, categories, specifications,
  dimensions, tags, and box contents, with category, region, availability, price,
  lifecycle, and asset filters.
- Browse a thumbnail gallery with keyboard navigation, a zoomable lightbox, and
  complete product provenance. Preview validated STL and 3MF files with a shaded,
  reflective Three.js viewer that preserves embedded STL/3MF colors, materials, and
  textures when present; STEP/STP and other files remain downloadable.
- Use normalized 800×800 display images in cards, galleries, and lists. The archive
  retains each exact source image and records the derived image's crop/resize
  provenance; title bars are removed only after a conservative border-color match.
- Compare regional variant prices, availability, identifiers, and official links in
  one table with concise display names. Identify project kits at a glance, read
  structured narrative descriptions, and browse included-item tables—including
  variant-specific kit quantities—with local catalog and official storefront links.
  Official storefront and related external links open in a separate browser tab.
- Browse models and documents grouped by an exact official variant part-number match;
  product-wide packages and files without an unambiguous match stay visibly shared.
- Select products directly from the searchable catalog with checkboxes, keep the
  selection across filters and pages, and add it to a populated list picker or create
  a new list from the selection drawer.
- Create parts lists with just a name. Add variants from different stores to the same
  list and choose a price source per item or batch. With no regional source, only a global
  offer is used. Each export includes the price source for each line. Lists also support
  quantities, notes, saved price snapshots, and named-user viewer/editor sharing.
- Open **Projects** to start a build with an empty list or use an existing list you own.
  Add a description, private notes, printer, material, and reference links. Project
  details are private to the owner. The parts list and build tracker keep their sharing
  permissions. Deleting a project keeps its list and build progress.
- Track a build on each parts list with a status (planned, in progress, paused or
  completed), build notes, checklist steps, and completed quantities for individual
  hardware lines. Progress saves in the user-state database and survives reloads and
  app restarts. Owners and editors can update it; viewers can read it. Changing a line
  quantity preserves its progress, capped at the new quantity; removing a line removes
  that line's progress. Status is an explicit user choice, separate from part and
  checklist completion.
- Export a project ZIP from a parts list. The package contains the existing JSON and
  CSV list exports, `build-progress.json`, full product metadata, available local
  models/archives/documents, and a SHA-256/provenance/rights manifest. Images are
  optional. Files are included once per product, retaining shared and other-variant
  files rather than guessing which models a variant needs. Missing or rejected files
  are recorded as unavailable. A changed file fails verification and aborts the export.
  Exports use temporary storage, allow up to 5 GiB of included file bytes, require the
  same list access as JSON/CSV exports, and never fetch external files.
- Use a browser-session login by default or explicitly remember a trusted device for
  30 days. Session tokens are random and only their keyed hashes are stored.
- Display current and captured subtotals separately per currency. There is no FX
  conversion. Taxes, duties, discounts, and shipping are excluded. Unknown,
  unavailable, or region/currency-inconsistent lines are counted and excluded rather
  than treated as zero.

The app never edits authoritative product JSON or taxonomy configuration.

## Local operation

For the shortest Docker-based path from the repository root:

```bash
./scripts/run-catalog-web.sh
```

The launcher rebuilds the generated catalog, creates the first administrator only when
needed, and binds to <http://127.0.0.1:8000>. Accounts and lists remain in the
`makersfridge-state` Docker volume. The local session secret is created once
at `.state/catalog-web.secret`; preserving it is required for remembered logins to
survive restarts. Use `--detach`, `--port PORT`, or `--no-build`; see `--help` for
environment overrides and all options.

For native development, run `./setup.sh` from the repository root, then:

```bash
uv run makersfridge build-db
export MAKERSFRIDGE_ROOT="$PWD"
export MAKERSFRIDGE_CATALOG_DB="$PWD/dist/makersfridge.sqlite"
export MAKERSFRIDGE_STATE_DB="$PWD/.state/catalog-web.sqlite"
export MAKERSFRIDGE_SECRET_KEY="$(openssl rand -hex 32)"
export MAKERSFRIDGE_SECURE_COOKIES=0
uv run makersfridge-web create-admin admin
uv run makersfridge-web serve --host 127.0.0.1 --port 8000
```

`MAKERSFRIDGE_SECURE_COOKIES=0` is only appropriate for loopback HTTP. The default is
secure cookies. State migrations are forward-only and run automatically at startup;
`uv run makersfridge-web migrate` can apply them explicitly.
State schema v2 adds separate build/progress tables without rewriting existing list
rows or saved prices. Back up the state database before upgrading. To roll back to an
older application, stop the service and restore the pre-upgrade state backup; do not
manually remove migration tables or lower `user_version`. The catalog schema remains v5.

### Display images in a metadata-only checkout

From the repository root, run `uv run makersfridge fetch-images` with Git LFS installed.
This downloads the cover and gallery images. Refresh the catalog afterward. The running
server reads the images from disk, so the database and application can stay running.
Use `git lfs pull` to download the whole asset archive for a portable build.

## Portable standalone build

Official downloads include optional shared ZIP data packs for a complete offline install.
Extract the app and all packs from the same release into one directory. Builds with
**Settings → Catalogs** also start with just the app. Choose vendors at first launch or
install them later. The complete offline packs include `catalog-manifest.json`, and
startup checks verify their contents. See
[the release guide](../../RELEASE.md) for installation, checksums, unsigned-build
prompts, and acceptance. Local builds remain bundled unless `--layout split` is used.

From the repository root, with all Git LFS objects present, build a native portable
app for the current Windows, macOS, or Linux machine:

```bash
npm --prefix apps/catalog-desktop ci
uv run --package makersfridge-web --extra standalone \
  python scripts/build-standalone.py
```

The end user extracts the generated archive and runs `makersfridge` (or
`makersfridge.exe`), or opens the macOS app bundle. No Docker, Python
installation, account, password, or internet connection is needed. Electron presents
the catalog in its own window and manages a private service bound only to `127.0.0.1`.
Projects and parts lists belong automatically to the local user and are saved in the
OS-specific user state directory.

Portable assets are normal files under `assets/<product-id>/`, organized into shallow
`Images`, `Models`, `Archives`, `Documents`, and `Other` folders. Original filenames
are preserved; readable source-name subfolders are added only when filenames collide.
This layout is deliberately separate from the content-addressed `data/blobs/` source
archive. Run the build on each target platform; the Electron shell and PyInstaller
sidecar are native builds rather than cross-compiled executables.

Unchecked login creates a browser-session cookie with a 14-day server-side ceiling.
Selecting **Remember me** creates a persistent cookie and matching server-side session
that expire after 30 days. Logging out revokes either kind immediately. Do not use the
remembered-login option on a shared device.

Administrators provision accounts without enabling public registration:

```bash
uv run makersfridge-web invite \
  --admin admin --base-url https://catalog.example.com
```

The command prints a one-use URL that expires in 24 hours; it sends no email.
The web server redacts invitation URLs from its access log. Configure any reverse
proxy to redact or skip access logs for `/invite/` requests as well.

## Docker deployment

First generate `dist/makersfridge.sqlite` on the host and ensure LFS objects are
present. The Compose configuration mounts the entire archive read-only so image and
model blob paths remain resolvable, while `catalog-state` is writable and persistent.

```bash
uv run makersfridge build-db
export MAKERSFRIDGE_SECRET_KEY="$(openssl rand -hex 32)"
docker compose -f apps/catalog-web/compose.yml build
docker compose -f apps/catalog-web/compose.yml run --rm catalog-web \
  makersfridge-web create-admin admin
docker compose -f apps/catalog-web/compose.yml up -d
```

The container runs as UID 10001 with a read-only root filesystem and binds to host
loopback port 8000. Put an HTTPS reverse proxy in front of it and preserve
`X-Forwarded-Proto`. Do not expose plain HTTP, weaken the security headers, mount the
archive writable, or run multiple replicas against the same state database.

Each server process runs one project ZIP export at a time. Exports over 8 MiB use
an `export-spool` directory beside the state database. Keep space on the state
volume for the archive, which can include up to 5 GiB of files.

The health endpoint is `/healthz`; it returns success only when SQLite schema v5 is
readable. After catalog JSON changes, atomically regenerate the host database and
restart the service:

```bash
uv run makersfridge build-db --output dist/makersfridge.sqlite
docker compose -f apps/catalog-web/compose.yml restart catalog-web
```

## Model library

Open **Model library → Import a model** to add a STEP, STP, STL, or 3MF file. Each file
can be up to 32 MiB, and each account can store up to 512 MiB. Imports start private.
**Publish model** makes a file searchable and downloadable under **Published models**
for people with access to the installation. The owner can unpublish or delete it.

To propose a model for an official release, use **Download submission bundle** and
give the ZIP to the catalog maintainers along with an author name, a source URL, and
the redistribution license. Approved contributions go through
[maintainer review and catalog import](../../docs/catalog-maintenance.md#include-a-submitted-model-in-a-release).

For an agent-assisted import, use **Generate import code**. Give the app address to the
updated CAD skill and enter the code at the helper's terminal prompt, or set
`MAKERSFRIDGE_IMPORT_TOKEN` in its process environment. The code expires after
15 minutes or one successful import.
[CAD skill import instructions](../../skills/makersfridge-cad/references/catalog-workflow.md#import-a-model)

CAD files and their metadata are stored together in the app's state database. Keep the
same desktop profile or web state volume when upgrading. The state backup below includes
both model bytes and publication settings.

## Custom catalogs

Open **Custom catalogs** from the hardware catalog. Upload a Maker's Fridge catalog ZIP
or enter a direct public HTTPS link to the same ZIP. The URL must return the ZIP without
redirecting. For hosts with redirects, download the file and use **Import ZIP**.

Imported products appear in your catalog search, filters, and product pages. You can save
them to your own private parts lists and include local assets in project ZIP exports.
Imports belong to your account. Lists containing private catalog products stay private.

Reimport a bundle with the same manifest ID to refresh that catalog. Use the same
product IDs to retain links from saved lists. Products omitted from the new bundle
become inactive and remain available to existing lists. The app stores imported products
and assets in the state database, so the state backup and restore workflow includes them.

The ZIP limit is 64 MiB. A bundle can contain up to 1,000 products and 128 MiB of
uncompressed content. [Create a catalog ZIP](../../docs/catalog-maintenance.md#package-a-custom-catalog)

## Backup, restore, and upgrades

Back up state with SQLite's online backup API from the running container volume:

```bash
docker compose -f apps/catalog-web/compose.yml exec catalog-web \
  python -c "import sqlite3; s=sqlite3.connect('/state/catalog-web.sqlite'); d=sqlite3.connect('/state/catalog-web.backup.sqlite'); s.backup(d); d.close(); s.close()"
```

Copy `/state/catalog-web.backup.sqlite` out of the volume and store it securely. It
contains account data, private lists, and CAD files. Test restores periodically. To restore, stop
the service, preserve the current database, copy the selected backup to
`/state/catalog-web.sqlite`, then start the service and verify `/healthz` plus a login.
Never restore while the application is running.

Before upgrades, back up state, fetch LFS objects, rebuild the catalog database, build
the new image, and start one instance. Forward migrations run during startup. Roll back
the image only together with the pre-upgrade state backup if a migration is involved.

## Frontend development and tests

Node.js 22 is only required to rebuild the committed browser bundle:

```bash
cd apps/catalog-web/frontend
npm ci
npm audit --audit-level=high
npm run build
npm run typecheck
npx playwright install chromium
npm run test:e2e
```

Playwright expects the app at `http://127.0.0.1:8000`, an `e2e-admin` account, and its
password in `E2E_PASSWORD`. GitHub Actions creates an isolated catalog/state pair and
runs the full login, search, detail, and list-creation flows automatically.

The generated `static/viewer.js` must be committed with its TypeScript source so the
application image never depends on a third-party CDN at runtime.

## Data and rights

In the source archive and Docker deployment, images and models remain content-addressed
under `data/blobs/sha256/`; the web service only exposes assets referenced by
`(product_id, asset_id)` in the generated database. Portable builds instead materialize
those references as ordinary named files under `assets/`.
Public mirroring does not establish redistribution rights. Rights, provenance,
non-affiliation, and takedown terms in the repository `NOTICE.md` apply equally to the
web interface.
