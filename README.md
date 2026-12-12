# Maker's Fridge

<img src="apps/catalog-web/src/makersfridge_web/static/makersfridge-logo.png" alt="Maker's Fridge logo" width="300">

Find the ingredients for your next build. Browse hardware, download CAD files, and keep your
parts list and build progress together in one offline app.

## Get the app

[**Download Maker's Fridge**](https://github.com/dev-zetta/makersfridge/releases/latest) for
Windows x64, macOS (Apple Silicon or Intel), or Linux x64.

1. Download the app archive for your computer and **all `makersfridge-data-*.zip` files**
   from the same release.
2. Extract the app archive and the data ZIPs into the same folder.
3. Open Maker's Fridge. The catalog works offline and needs no account.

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
- **Keep track of a build.** Save parts and quantities, add notes and checklists, and export
  a project ZIP with the list and available design files.

![Maker's Fridge catalog showing the USA region, supplier filters, and product cards](docs/images/catalog-gallery.png)

## Documentation

- [Catalog coverage and sources](docs/catalog-sources.md)
- [Self-host the web app or build from source](apps/catalog-web/README.md)
- The Maker's Fridge CAD skill was optimized for offline catalog access and reviewed
  with NVIDIA SkillSpector. [Install the CAD skill and reproduce the scan](skills/README.md).
- [Maintain the archive](docs/catalog-maintenance.md) · [Contribute](CONTRIBUTING.md)

[Changelog](CHANGELOG.md) · [Third-party notices](NOTICE.md)
