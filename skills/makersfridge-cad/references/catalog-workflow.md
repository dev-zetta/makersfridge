# Catalog commands and CAD handoff

The bundled helper requires Python 3.10+ and has no third-party dependencies.
Set `SKILL_DIR` to the installed skill directory and `CATALOG` to the catalog selected
for this project. Run `python "$SKILL_DIR/scripts/catalog.py" --help` to list commands.
Commands return JSON on stdout. Operational failures return a nonzero status with
a message on stderr.

## Import a model

In the running Maker's Fridge app, open **Model library** and choose **Generate import
code**. Use the app origin shown there and select a STEP, STP, STL, or 3MF file
up to 32 MiB. The helper uses HTTPS or an HTTP literal loopback address for a
desktop or local server. Run in an interactive terminal to enter the code without
echoing it, or supply it through the `MAKERSFRIDGE_IMPORT_TOKEN` environment variable.

```bash
python "$SKILL_DIR/scripts/catalog.py" import ./enclosure.step \
  --app-url https://makersfridge.example.com --name "Controller enclosure"
```

The receipt contains the draft's ID, app-relative URL, size, and SHA-256. Open it in
the app to publish to that installation or use the app's upstream submission
workflow. Each code can authorize one import. If the connection fails without a
receipt, check **My models** before trying again.

When adding a mechanical reference for physical hardware to the product catalog,
include the CAD file and a clear photo in the same custom catalog product record.
Choose a manufacturer or retailer image of the matching variant and record its
source URL and rights. Label the photo as representative if the exact board or
part cannot be verified. Import the ZIP through **Catalog settings**, then check
that the product card shows the photo and the product page offers the CAD file.

## Catalog layouts

| Input to `--catalog` | Metadata source | Asset base |
| --- | --- | --- |
| Archive checkout | `data/products/*.json` (preferred over a generated DB) | Checkout root |
| Portable data directory | `catalog.sqlite` | Directory containing the database |
| SQLite file | The named database, opened read-only | Directory containing the database |
| Downloaded vendor catalog | Verified `data/products/*.json` | Vendor cache entry |

Use a portable database with the assets from the same release. A repository-generated
`dist/makersfridge.sqlite` has paths relative to the checkout, so point the helper
at the checkout itself. Use public product data for lookup and keep private
parts-list and build progress in the app. These catalog commands work offline.
Asset paths stay within the checkout, portable directory, or vendor cache. A
catalog record's hash checks the file against that record. To verify
the provenance of a local archive, use the release checksums.

## Download a vendor catalog

When a product or CAD file is missing locally, list the official vendors and download
the relevant one. Use the record's `supplier_id` when known. Fetch metadata first if
you only need to search, then add offline files if the exact part needs a CAD reference.

```bash
python "$SKILL_DIR/scripts/catalog.py" vendors
python "$SKILL_DIR/scripts/catalog.py" fetch-vendor freecad-library
python "$SKILL_DIR/scripts/catalog.py" fetch-vendor freecad-library --assets
```

The first command reports catalog version numbers, changelogs, and download sizes.
Pass the fetch receipt's `catalog` path as `--catalog` to `search`, `show`, and
`export`. Packs are verified against the official registry, and their product IDs remain
stable. Downloads use a persistent cache separate from the desktop app. Set
`--cache` to choose another directory. Cached catalogs work offline through the
existing `--catalog` commands.

After fetching assets, check `show` again for the exact product, variant, and model
ID. The public catalog includes source links when files cannot be redistributed.
Keep those links and any included `NOTICE.txt` with the handoff.

## Search and inspect

```bash
python "$SKILL_DIR/scripts/catalog.py" --catalog "$CATALOG" search "bearing" --limit 5
python "$SKILL_DIR/scripts/catalog.py" --catalog "$CATALOG" search "EA028" --region eu
python "$SKILL_DIR/scripts/catalog.py" --catalog "$CATALOG" show ea028-high-performance-bearings
```

`search` returns `items`, `total`, and `limit`. All query terms must match searchable
metadata; this is literal matching rather than SQLite query syntax or semantic search.
`--region` narrows results and their offer/variant summaries to `us`, `eu`, `uk`, `ca`,
`au`, `jp`, `kr`, or `asia`. Community models without offers or variants appear in
every region. Results use the catalog's stored price and availability snapshots.
`show` returns full product metadata, including inactive products when addressed by ID.
Product IDs are stable family identifiers; variant IDs are region-specific strings.

Assets include `availability` and, when safe and local, `local_path`. An available file
has not yet been fully hash-verified; export performs that check. Missing, rejected,
unsafe, or Git LFS pointer files cannot be exported. `rejection_reason` explains known
archive restrictions; a `source_url` alone does not mean a download was archived.

Measurements retain their label, `raw_value`, optional decimal `numeric_value`, `unit`,
`applies_to`, and provenance. Some products have useful dimensions only in specifications
or source tables. Neither product photographs nor a size-like filename establishes a
manufacturing dimension. Preserve the original precision and state any conversion.

## Verified export

```bash
mkdir -p ./hardware
python "$SKILL_DIR/scripts/catalog.py" --catalog "$CATALOG" \
  export PRODUCT_ID --asset-id MODEL_ASSET_ID --asset-id DRAWING_ASSET_ID \
  --output ./hardware/selected-hardware
```

Choose IDs from `show`; export does not choose a variant on the agent's behalf.
Repeated `--asset-id` selects multiple files. Each exported file retains its original
metadata and has a `package_path` in `manifest.json`. Hash and size verification
must succeed before the new output directory is published. A failed export removes
its temporary directory. Choose a new destination for each export. Files remain
ordinary files: archive members already extracted by the archive can be selected,
but selecting an archive exports the archive itself.
Run the example from the CAD project. The parent of `--output` must already
exist. Use `mkdir -p` on Linux or macOS or create the folder in Windows Explorer.

Retain `product.json` and `manifest.json` beside the CAD project. Record the chosen
variant separately because files may apply to a whole product family. Avoid inferring
variant applicability solely from the presence of one model on a product page.

## Local hardware BOM

For a CAD project without an existing catalog parts list, save a project-local JSON
BOM alongside editable CAD source. These are suggested handoff fields, not a catalog
API or an import format:

```json
{
  "items": [
    {
      "product_id": "ea028-high-performance-bearings",
      "region": "eu",
      "variant_id": "COPY_EXACT_ID_FROM_SHOW",
      "part_number": "EA028",
      "quantity": 1,
      "quantity_unit": "pack",
      "physical_part_quantity": 2,
      "reference_manifest": "hardware/ea028/manifest.json",
      "design_parameters": {
        "radial_clearance_mm": 0.2
      },
      "assumptions": ["Clearance is a design choice pending a fit test"]
    }
  ]
}
```

Copy actual IDs into the BOM; do not leave the example placeholder. The clearance is
illustrative, not a recommended tolerance for every material or manufacturing process.
Verify pack contents for the chosen variant: the example means one pack containing
two bearings. Price purchasable packs and keep the physical count explicit.
When recording a price, retain currency, amount as a decimal string, and the offer's
`retrieved_at`; leave unavailable prices null. Sum only matching region/currency data.

## Existing catalog projects

The catalog UI can export a parts-list project ZIP containing `parts-list.json`,
`build-progress.json`, `products/*.json`, available design files, and `manifest.json`.
Use that export when the user already maintains a parts list. Its manifest uses
`status` (`included`, `excluded`, or `unavailable`) and `package_path`; inspect those
and verify hashes before CAD use. These ZIPs are distinct from this helper's
single-product export and are not accepted as `--catalog` inputs.

Keep the user's build status and completed quantities with the project. Use the
app's normal UI for requested parts-list edits and the offline helper for catalog lookup.
