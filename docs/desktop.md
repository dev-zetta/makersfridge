# Install Maker's Fridge

## Download and open

1. Open the [latest release](https://github.com/dev-zetta/makersfridge/releases/latest) and
   choose the archive for your computer. On a Mac, choose Apple Silicon or Intel. Windows
   and Linux builds are for x64.
2. Download every shared data ZIP from the same release. v1.4.0 has four packs named
   `makersfridge-data-1.4.0-001.zip` through `makersfridge-data-1.4.0-004.zip`.
3. Check the downloads against the release's `SHA256SUMS.txt`, then extract the app and
   every data ZIP into the same folder. On Windows, use a short path such as
   `C:\MakersFridge`.
4. Launch the app. Windows uses `makersfridge.exe`, macOS uses the `.app`, and Linux uses
   `makersfridge`.

The app works offline without an account and ships with everything it needs. Its startup
check can take up to two minutes on slower storage. If the app reports missing or mismatched
data, look for `catalog.sqlite`, `catalog-manifest.json`, and `assets/` beside the app and
check that all archives came from the same release.

These builds are unsigned, so your operating system may show an unknown-publisher prompt.
Verify the source and checksums before opening the app and leave your system-wide
protections enabled.

## Upgrade or go back

Close the app and back up its user data before upgrading. Extract the new release into a
fresh folder and keep your previous app and data packs until you've checked your saved lists
and models. Lists, build progress, and imported CAD files live together in the OS user's
application data, outside the folder you extract. Close the app before restoring a backup.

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
