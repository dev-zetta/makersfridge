# MEAN WELL LRS mounting references

In **Settings → Catalogs**, update MEAN WELL to version 2 and download its
offline files. Search by full part number, such as `LRS-350-24`. The suffix
identifies the output voltage. The family number alone does not give the
exact wattage. For example, the LRS-350-5 is rated at 300 W.

Each product links to the manufacturer's specifications, detailed STEP archive
and a representative MEAN WELL Australia photo. Use the rating on the actual
unit to identify its voltage. These photos can show a different voltage or
revision. Desktop versions through 1.8.1 can open the photo under **Related
links**. Builds with the MEAN WELL Australia host enabled also cache the
photo for offline viewing after its first successful load.

## Choose a model

| Family and datasheet | Outputs covered (V) | Nominal case L × W × H (mm) | Detailed manufacturer STEP inspection |
| --- | --- | --- | --- |
| [LRS-35](https://www.meanwell.com/Upload/PDF/LRS-35/LRS-35-SPEC.PDF) | 5, 12, 24 | 99 × 82 × 30 | 31.4 mm overall height |
| [LRS-50](https://www.meanwell.com/Upload/PDF/LRS-50/LRS-50-SPEC.PDF) | 5, 12, 24 | 99 × 82 × 30 | 31.4 mm overall height |
| [LRS-75](https://www.meanwell.com/Upload/PDF/LRS-75/LRS-75-SPEC.PDF) | 5, 12, 24 | 99 × 97 × 30 | One invalid housing face. Use the drawing for the base pattern. |
| [LRS-100](https://www.meanwell.com/Upload/PDF/LRS-100/LRS-100-SPEC.PDF) | 5, 12, 24 | 129 × 97 × 30 | N2 revision. Both base centers have X = 78 mm. |
| [LRS-150](https://www.meanwell.com/Upload/PDF/LRS-150/LRS-150-SPEC.PDF) | 12, 24 | 159 × 97 × 30 | Shared family outline |
| [LRS-200](https://www.meanwell.com/Upload/PDF/LRS-200/LRS-200-SPEC.PDF) | 5, 12, 24 | 215 × 115 × 30 | 147 mm wide including feet. The .zip download contains RAR data. |
| [LRS-350](https://www.meanwell.com/Upload/PDF/LRS-350/LRS-350-SPEC.PDF) | 5, 12, 24 | 215 × 115 × 30 | N2 revision, 30.9 mm overall height, no feet in the STEP |

For a mounting bracket, use the **offline MakersFridge STEP**. It locates the
nominal case and mounting axes from each datasheet's mechanical drawing on
page 4. In the top view the terminal end is at X = 0, the lower edge is Y = 0
and the base is Z = 0. X points right, Y up the page and Z out of the page.
The circular marks are 1 mm deep at nominal thread diameter. They indicate
centers only. Read the actual tolerances and screw length callouts on the
drawing before sizing fasteners. Allow separately for feet, protrusions,
access to terminals, cable bends and ventilation.

For detail, use the **manufacturer STEP** under Related links. These files are
shared by family. Check the revision and the physical unit before relying on
clearances. In the LRS-75 STEP, two X positions measure 20.62 and 75.64 mm.
The nominal reference uses 20.5 and 75.5 mm from the drawing. Avoid boolean
operations on the manufacturer's invalid housing.

### CAD skill

With the [CAD skill](../skills/README.md) installed, ask the agent to fetch
MEAN WELL with offline files, inspect the exact part, and export the
MakersFridge mounting STEP by asset ID. The same workflow from a terminal is

```bash
helper="$HOME/.agents/skills/makersfridge-cad/scripts/catalog.py"
python3 "$helper" fetch-vendor mean-well --assets
# Set CATALOG to the catalog path printed above.
python3 "$helper" --catalog "$CATALOG" show mean-well-lrs-350-24
# Set MODEL_ID to the model asset ID from show. Use a fresh output folder.
python3 "$helper" --catalog "$CATALOG" export mean-well-lrs-350-24 \
  --asset-id "$MODEL_ID" --output ./lrs-350-reference
```

### Source review and regeneration

The [December 19, 2026 review](mean-well-sources.json) records the PDF and
photo sources, archive and member hashes, solid counts, measured bounds, and
mounting centers from Open Cascade. Datasheet page 2 supplies per-variant
electrical specifications. Only the original MakersFridge mounting models
are included as files in the vendor pack. Each includes its MIT notice.
Manufacturer models, photos and documentation remain external, with no
redistribution grant assumed.

Run the [reference generator](../integrations/cad/examples/mean_well_mounts.py)
with cadquery-ocp (tested with OCP 8.0.1.1) to rebuild the seven STEP files
from the nominal dimensions. It checks each export by reimporting the solid
and verifying its bounds and volume.

```bash
python integrations/cad/examples/mean_well_mounts.py dist/mean-well-mounts
```

The version 2 release includes the seven stand-alone mounting files and
`MakersFridge-LRS-LICENSE.txt` alongside the normal vendor packs and both
registries. Keep those original download URLs available for supplier refreshes.
Use a new tag for changed models.

## DIN-rail research

The following families offer another 15 candidate variants at the requested
voltages. This review checked voltage listings and archive contents only.
These DIN-rail references are outside the 20 enclosed LRS products in version 2.

| Family | Candidate outputs (V) |
| --- | --- |
| [HDR-15](https://www.meanwell.com/webapp/product/search.aspx?prod=HDR-15), [HDR-30](https://www.meanwell.com/webapp/product/search.aspx?prod=HDR-30), [HDR-60](https://www.meanwell.com/webapp/product/search.aspx?prod=HDR-60) | 5, 12, 24 |
| [NDR-75](https://www.meanwell.com/webapp/product/search.aspx?prod=NDR-75), [NDR-120](https://www.meanwell.com/webapp/product/search.aspx?prod=NDR-120) | 12, 24 |
| [NDR-240](https://www.meanwell.com/webapp/product/search.aspx?prod=NDR-240), [NDR-480](https://www.meanwell.com/webapp/product/search.aspx?prod=NDR-480) | 24 |

Select `HDR-30.stp` explicitly from the HDR-30 archive. It also contains
HDR-60 and RSD-60 files. Check rail clip geometry and removal clearance
before adding these families.
