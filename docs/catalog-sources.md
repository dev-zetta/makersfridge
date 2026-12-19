# Catalog coverage and sources

Maker's Fridge catalogs hardware with its published specifications, prices where available,
and reviewed design files. Filter the catalog by supplier, category, and region or search by
part number. Global offers and reference parts remain visible in regional views. Supplier
availability describes storefront offers. Your saved quantities and build progress belong to
your lists.

## Bambu Lab Maker's Supply

The archive checks the USA, Canada, EU, UK, Australia, Japan, Korea, and Asia storefronts.
Regional variants retain their published prices, part numbers, and official links. Related
MakerWorld projects are source links, with their files hosted on MakerWorld.

Kits show included items and variant-specific quantities where published, with links to
matching catalog entries and official listings. The exact official titles stay in the source
records. The app groups downloads by variant when filenames or archive paths contain an
unambiguous official part number. Family-wide and ambiguous files appear in a shared group.

## Boards and modules

The initial mappings in [`config/supplier-pilots.json`](../config/supplier-pilots.json)
cover BIGTREETECH SKR Mini E3 V3.0, original EBB36 CAN V1.0, and CB2, BIQU's original Hermit
Crab, and Waveshare's 27478 round HDMI display and 29957 AMOLED display with battery. The
EBB36 and Hermit Crab are reference entries without a current offer. The configurable AMOLED
page does not establish a per-SKU price. Records label unconfirmed hardware or CAD
revisions. These mappings apply only to the named hardware and revisions.

| Supplier | Reviewed entries |
| --- | --- |
| Raspberry Pi | Pi 5, Pico, Pico W, and Pico 2 have verified STEP models. Pi 4 Model B has a dimensional drawing. Pico 2 W has documentation. |
| Espressif | ESP32-WROOM-32E, ESP32-S3-WROOM-1, ESP32-C3-MINI-1, and ESP32-C6-WROOM-1 have verified STEP models. ESP32-DevKitC V4 and ESP32-S3-DevKitC-1 v1.1 have dimensional drawings. |
| Waveshare | ESP32-S3-Zero, ESP32-S3-Touch-LCD-4.3, RP2040-Zero, and RP2350-Zero have verified STEP models. |

ESP32 search finds both Espressif modules and Waveshare boards. Supplier filters identify
the manufacturer of each board. A model applies to its documented module or board. Reference
records omit unconfirmed variant SKUs, reseller price, and stock. Any published supplier
offer outside Bambu's regional catalog retains the source currency and represents the global
storefront. Local taxes and shipping depend on the seller.

## Enclosed power supplies

The [MEAN WELL LRS review](mean-well.md) covers 20 power supplies across
seven families, with nominal mounting models for offline use and links to the
manufacturer's detailed STEP files. Use the complete part number for electrical
ratings. Several voltages share a mechanical reference.

## PC and NAS parts

- **Noctua fans.** Official STEP models cover the NF-A6x25 PWM (60 mm), NF-A9 PWM (92 mm),
  NF-A12x25 PWM (120 mm), and NF-A14x25 G2 PWM (140 mm). Frame size, padded envelope, and
  mounting-hole pitch are separate dimensions. The original usage terms accompany the
  restricted manufacturer references. [Noctua source review](noctua-source-review.md)
- **Drive models.** The FreeCAD Parts Library provides generic 2.5-inch SATA (7 mm) and
  3.5-inch SATA STEP models. The records retain the pinned revision, CC-BY 3.0 evidence, and
  author attribution. [FreeCAD source review](freecad-source-review.md)
- **Power supply dimensions.** Generic ATX and SFX entries link to Intel's mechanical
  drawings and record body dimensions. The catalog labels them as **Generic reference**,
  including in saved lists. Use the actual hardware to confirm fit, connector layout, and
  cable clearances. [PC reference sources](pc-reference-sources.md)

## Motion hardware and starter parts

OpenBuilds references include 500 mm STEP models for V-Slot 20×20, 20×40, 20×60, and 20×80
profiles and C-Beam 40×80. The set also includes Solid V and Mini V Delrin/POM wheels, a 6
mm eccentric spacer, and models for NEMA 17, NEMA 23, and NEMA 23 High Torque steppers. The
catalog labels these as legacy references, from the original STEP Parts Library 1.5 with a
pinned mirror revision, attribution, and CC-BY-SA 4.0 notice. These records omit current
SKU, price, and stock. Check the selected rail and motor against the documented model,
including body length, shaft, connectors, and cable clearances.
[Mechanical source review](openbuilds-mechanical-sources.md) ·
[Motor source review](openbuilds-motor-sources.md)

The starter sets cover linear motion, connectors and panel controls, power and battery
hardware, sensors, enclosures, and small actuators. Use the category filter or search by
manufacturer part number. The Downloads section shows verified CAD and drawings. When a
manufacturer publishes a combined CAD library, the reference points to that library and
identifies the matching member when the source establishes it. The app previews STL and 3MF.
STEP/STP remains available for download, project ZIP export, and CAD tools.

## Source records and asset rights

Adapters normalize official storefront data and reviewed CAD links. GitHub model references
pin the repository commit and file path. Each asset records its SKU applicability, revision,
role, source, hash, and license evidence. Download archives preserve `LICENSE`, `COPYING`,
`NOTICE`, and `README` files alongside extracted CAD. Archive validation precedes
extraction, and macOS AppleDouble files are skipped.

Source definitions in [`config/supplier-sources/`](../config/supplier-sources/) use relative
JSON includes confined to the configuration directory. Duplicate IDs and include cycles fail
validation. Resume fingerprints cover all included files, and source definition changes
during an import prevent promotion. See the
[maintenance guide](catalog-maintenance.md#import-reviewed-supplier-records) for import
commands.

Keep original terms when using source files. A public download may carry restrictions.
Assets with no confirmed license retain `unknown` rights. MIT-style grants use `permissive`,
and explicit grants with conditions use `licensed` and retain the license source. Espressif
KiCad library models keep their CC-BY-SA 4.0 notice and KiCad exception. See the
[third-party notices](../NOTICE.md) for attribution and takedown requests.
