# Maker's Fridge

<img src="apps/catalog-web/src/makersfridge_web/static/makersfridge-logo.png" alt="Maker's Fridge logo" width="300">

Find the ingredients for your next build. Browse hardware, download CAD files, and keep your
parts list and build progress together in one offline app.

## Get the app

[**Download Maker's Fridge**](https://github.com/dev-zetta/makersfridge/releases/latest) for
Windows x64, macOS (Apple Silicon or Intel), or Linux x64.

1. Download and extract the app archive for your computer.
2. Open Maker's Fridge and select vendors to install, or skip setup and choose them later.
3. For a full offline install, extract all `makersfridge-data-*.zip` packs from the release
   beside the app.

[Desktop installation and upgrades](docs/desktop.md)

## What you can do

- **Find parts that fit.** Search 451 products in v1.4.0, from printer boards and
  microcontrollers to fans, motors, and enclosure hardware. Filter by supplier, category, or
  region.
- **Grab the design files.** Check dimensions and source links, preview STL and 3MF models,
  and download available CAD files.
- **Keep your own CAD library.** Import your models, publish them on your installation,
  or prepare a submission for a future Maker's Fridge release.
- **Bring your own catalog.** Import your products and CAD references from a catalog ZIP
  or a direct HTTPS link, then find them alongside the built-in products.
- **Choose which vendors to install.** Download vendor product catalogs independently from
  **Settings → Catalogs** on desktop and add available CAD files for offline use.
- **Keep track of a build.** Start a project with a parts list that can include multiple
  stores. Save printer and material details, reference links, notes, and checklist progress.
  Export the parts list and available design files as a ZIP.

![Maker's Fridge catalog showing the USA region, supplier filters, and product cards](docs/images/catalog-gallery.png)

## Documentation

- [Catalog coverage and sources](docs/catalog-sources.md)
- [Self-host the web app or build from source](apps/catalog-web/README.md)
- [Install the agent skills](skills/README.md) for verified hardware references and
  organic modeling. [Connect Blender](integrations/cad/blender.md) to shape a printable
  grip around a catalog bearing, inspect the fit and keep the editable design.
- [Maintain the archive](docs/catalog-maintenance.md) · [Contribute](CONTRIBUTING.md)

[Changelog](CHANGELOG.md) · [Third-party notices](NOTICE.md)
