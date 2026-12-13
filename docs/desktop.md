# Install Maker's Fridge

## Download and open

1. Open the [latest release](https://github.com/dev-zetta/makersfridge/releases/latest) and
   choose the archive for your computer. On a Mac, choose Apple Silicon or Intel. Windows
   and Linux builds are for x64.
2. Verify the download against the release's `SHA256SUMS.txt`, then extract the archive.
   For version 1.6.0 and earlier, also extract every shared `makersfridge-data-*.zip` pack
   from the same release into that folder. On Windows, use a short path such as
   `C:\MakersFridge`.
3. Launch the app. Windows uses `makersfridge.exe`, macOS uses the `.app`, and Linux uses
   `makersfridge`.

Builds with **Settings → Catalogs** let you pick vendors on first launch or skip setup.
Product downloads run in the background. Install, update, or hide catalogs in Settings and
download optional offline files where available. Hiding a vendor leaves existing lists and
their product links available. **Custom catalogs** accepts your own ZIPs and direct HTTPS links.
Vendor entries display their numbered version and provide a changelog in Catalog settings.
Product photos bundled with a catalog are available offline. The desktop app can also
load and cache previews from reviewed vendor sources as you browse, so those previews
remain available offline after the first successful load.

For a complete offline install, use every data ZIP from the same release. Check that
`catalog.sqlite`, `catalog-manifest.json`, and `assets/` are next to the app. Startup checks
the archived files, which can take up to two minutes on slower storage.

These builds are unsigned, so your operating system may show an unknown-publisher prompt.
Verify the source and checksums before opening the app and leave your system-wide
protections enabled.

## Upgrade or go back

Close the app and back up its user data before upgrading. Extract the new release into a
fresh folder and keep your previous app and data packs until you've checked your saved lists
and models. Projects, lists, build progress, and imported CAD files live in the OS user's application
data. Back up the entire profile to include installed vendor catalogs and downloads.
Close the app before restoring a backup.

Open [Model library](../apps/catalog-web/README.md#model-library) from the catalog to import
your own CAD files, publish them on your installation, or prepare a release submission.

Upgrading from **Maker's Supply Archive** keeps your existing desktop profile when a Maker's
Fridge profile has yet to be created. The legacy profile holds lists, build progress,
secrets, and browser storage. Browser preferences and selections migrate on first use, and
existing sessions and region cookies remain readable. Releases through v1.3.0 retain their
original download filenames.

## Advanced settings

Desktop paths can be overridden with `MAKERSFRIDGE_DESKTOP_DATA` and
`MAKERSFRIDGE_DESKTOP_STATE`. Existing `MAKERS_SUPPLY_DESKTOP_DATA` and
`MAKERS_SUPPLY_DESKTOP_STATE` settings remain accepted. The new names take precedence.

See the
[standalone build instructions](../apps/catalog-web/README.md#portable-standalone-build) to
build the app yourself, or the [release guide](../RELEASE.md) for packaging and verification
details.
