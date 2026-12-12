from pathlib import Path
from subprocess import CalledProcessError
from typing import Annotated

import typer

from makersfridge.assets import materialize_product
from makersfridge.backfill import CachedAssetBackfill
from makersfridge.catalog_bundle import pack_catalog
from makersfridge.config import STORES
from makersfridge.database import build_database
from makersfridge.diffing import diff_products
from makersfridge.enrichment import enrich_products
from makersfridge.http import ArchiveHttpClient
from makersfridge.images import ImageProcessor
from makersfridge.lfs import fetch_catalog_images, lfs_preflight
from makersfridge.metadata_backfill import CachedMetadataBackfill
from makersfridge.model_submission import import_model_submission
from makersfridge.models import Region
from makersfridge.storage import Catalog
from makersfridge.suppliers import SUPPLIERS
from makersfridge.suppliers.sync import SupplierSyncEngine, SupplierSyncOptions
from makersfridge.sync import SyncEngine, SyncOptions
from makersfridge.validation import validate_catalog

app = typer.Typer(
    name="makersfridge",
    help="Build and inspect the Maker's Fridge archive.",
    no_args_is_help=True,
)


@app.command()
def version() -> None:
    """Print the installed package version."""
    from makersfridge import __version__

    typer.echo(__version__)


@app.command("validate")
def validate_command(
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
    check_blobs: Annotated[bool, typer.Option("--check-blobs/--no-check-blobs")] = True,
) -> None:
    """Validate product records and their referenced blobs."""
    issues = validate_catalog(Catalog(root.resolve()), check_blobs=check_blobs)
    for issue in issues:
        typer.echo(f"{issue.product_id}: {issue.message}", err=True)
    if issues:
        raise typer.Exit(1)
    typer.echo("catalog is valid")


@app.command("build-db")
def build_db_command(
    output: Annotated[Path, typer.Option(dir_okay=False)] = Path("dist/makersfridge.sqlite"),
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Build a queryable SQLite catalog from canonical JSON records."""
    build_database(Catalog(root.resolve()), output)
    typer.echo(str(output))


@app.command("import-model-submission")
def import_model_submission_command(
    bundle: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    author: Annotated[str, typer.Option(help="Public attribution for the model author.")],
    source_url: Annotated[str, typer.Option(help="Reviewed public source URL for the model.")],
    license_url: Annotated[
        str, typer.Option(help="Reviewed license or permission URL allowing redistribution.")
    ],
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Stage a reviewed model from a library submission ZIP in the catalog source."""
    try:
        product = import_model_submission(
            Catalog(root.resolve()),
            bundle,
            author=author,
            source_url=source_url,
            license_url=license_url,
        )
    except (OSError, RuntimeError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(f"Catalog product: {product.id}")
    typer.echo(f"Model blob: {product.assets[0].blob_path}")


@app.command("pack-catalog")
def pack_catalog_command(
    catalog_id: Annotated[str, typer.Option("--id", help="Stable publisher catalog ID.")],
    name: Annotated[str, typer.Option(help="Catalog display name.")],
    output: Annotated[Path, typer.Option(dir_okay=False, help="New ZIP destination.")],
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
    product_ids: Annotated[list[str] | None, typer.Option("--product-id")] = None,
) -> None:
    """Create a versioned catalog ZIP from canonical product records and blobs."""
    try:
        pack_catalog(
            Catalog(root), output, catalog_id=catalog_id, name=name,
            product_ids=tuple(product_ids or ()),
        )
    except (OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(str(output))


@app.command("enrich")
def enrich_command(
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
    check: Annotated[bool, typer.Option("--check")] = False,
) -> None:
    """Apply reviewed category and measurement rules to canonical records."""
    catalog = Catalog(root.resolve())
    products = catalog.products()
    changed = []
    for product, enriched in zip(products, enrich_products(products, catalog.root), strict=True):
        if enriched != product:
            changed.append(enriched)
    if check and changed:
        typer.echo(f"{len(changed)} product records need enrichment", err=True)
        raise typer.Exit(1)
    if not check:
        catalog.write_products(changed)
    typer.echo(f"{len(changed)} product records {'need' if check else 'received'} enrichment")


@app.command("materialize")
def materialize_command(
    product_id: str,
    output: Annotated[Path, typer.Option(file_okay=False)],
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Reconstruct one product's source and extracted files."""
    count = materialize_product(Catalog(root.resolve()), product_id, output.resolve())
    typer.echo(f"materialized {count} files into {output}")


@app.command("sync")
def sync_command(
    suppliers: Annotated[list[str] | None, typer.Option("--supplier")] = None,
    product_ids: Annotated[list[str] | None, typer.Option("--product-id")] = None,
    refresh_assets: Annotated[bool, typer.Option("--refresh-assets")] = False,
    regions: Annotated[list[Region] | None, typer.Option("--region")] = None,
    metadata_only: Annotated[bool, typer.Option("--metadata-only")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    resume: Annotated[bool, typer.Option("--resume")] = False,
    max_products: Annotated[int | None, typer.Option(min=1)] = None,
    delay: Annotated[float, typer.Option(min=2.0)] = 2.0,
    jitter: Annotated[float, typer.Option(min=0.0)] = 1.0,
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Sync official sources; select a supplier with --supplier or use --supplier all."""
    requested = tuple(dict.fromkeys(suppliers or ["bambu-lab"]))
    if requested == ("all",):
        requested = tuple(SUPPLIERS)
    if any(supplier not in SUPPLIERS for supplier in requested):
        raise typer.BadParameter(f"choose suppliers from {', '.join(SUPPLIERS)}, or all")
    if product_ids and "bambu-lab" in requested:
        raise typer.BadParameter("--product-id is supported for reviewed supplier pilots only")
    if refresh_assets and "bambu-lab" in requested:
        raise typer.BadParameter("--refresh-assets is supported for supplier pilots only")
    if refresh_assets and metadata_only:
        raise typer.BadParameter("--refresh-assets requires binary downloads")
    selected = tuple(regions) if regions else tuple(STORES)
    if "bambu-lab" in requested and any(region not in STORES for region in selected):
        raise typer.BadParameter("Bambu does not have a global storefront; select a Bambu region")
    if regions and "bambu-lab" not in requested:
        raise typer.BadParameter("supplier pilots use global offers; omit --region")
    with ArchiveHttpClient(delay=delay, jitter=jitter) as client:
        if "bambu-lab" in requested:
            result = SyncEngine(root.resolve(), client).run(
                SyncOptions(
                    regions=selected,
                    metadata_only=metadata_only,
                    dry_run=dry_run,
                    resume=resume,
                    max_products=max_products,
                )
            )
            typer.echo(result.diff.markdown())
            typer.echo("promoted" if result.promoted else "no tracked changes")
        pilot_suppliers = tuple(s for s in requested if s != "bambu-lab")
        if pilot_suppliers:
            result = SupplierSyncEngine(root.resolve(), client).run_suppliers(
                SupplierSyncOptions(
                    suppliers=pilot_suppliers,
                    product_ids=tuple(product_ids or []),
                    metadata_only=metadata_only,
                    dry_run=dry_run,
                    resume=resume,
                    max_products=max_products,
                    refresh_assets=refresh_assets,
                )
            )
            typer.echo(result.diff.markdown())
            typer.echo("promoted" if result.promoted else "no tracked changes")


@app.command("backfill-assets")
def backfill_assets_command(
    product_ids: Annotated[list[str] | None, typer.Option("--product-id")] = None,
    download: Annotated[bool, typer.Option("--download/--discover-only")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    resume: Annotated[bool, typer.Option("--resume/--no-resume")] = True,
    delay: Annotated[float, typer.Option(min=2.0)] = 2.0,
    jitter: Annotated[float, typer.Option(min=0.0)] = 1.0,
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Recover public assets from official product pages cached by synchronization."""
    with ArchiveHttpClient(delay=delay, jitter=jitter) as client:
        result = CachedAssetBackfill(root.resolve(), client).run(
            set(product_ids) if product_ids else None,
            download=download,
            dry_run=dry_run,
            resume=resume,
        )
    typer.echo(
        f"scanned {result.products_scanned} products; "
        f"{result.products_with_missing_assets} have missing assets; "
        f"discovered {result.assets_discovered}, downloaded {result.assets_downloaded}, "
        f"extracted {result.assets_extracted}, rejected {result.assets_rejected}; "
        f"{result.bytes_downloaded} bytes downloaded; "
        f"{result.cached_pages_missing} cached pages missing"
    )
    if download:
        typer.echo("promoted" if result.promoted else "no tracked changes")
    elif result.assets_discovered:
        typer.echo("discovery only; rerun with --download to archive these assets")


@app.command("backfill-metadata")
def backfill_metadata_command(
    product_ids: Annotated[list[str] | None, typer.Option("--product-id")] = None,
    check: Annotated[bool, typer.Option("--check")] = False,
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Recover descriptions and tables from official pages cached by synchronization."""
    result = CachedMetadataBackfill(root.resolve()).run(
        set(product_ids) if product_ids else None,
        promote=not check,
    )
    typer.echo(
        f"scanned {result.products_scanned} products; "
        f"{result.products_updated} records "
        f"{'need' if check else 'received'} metadata enrichment; "
        f"recovered {result.descriptions_recovered} descriptions and "
        f"{result.specifications_recovered} specification tables; "
        f"{result.cached_pages_missing} cached pages missing, "
        f"{result.cached_pages_failed} cached pages failed to parse"
    )
    if check and result.products_updated:
        raise typer.Exit(1)


@app.command("diff")
def diff_command(
    against: Annotated[Path, typer.Option(exists=True, file_okay=False)],
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Compare this catalog with another checkout or snapshot."""
    result = diff_products(
        Catalog(against.resolve()).products(), Catalog(root.resolve()).products()
    )
    typer.echo(result.markdown())


@app.command("lfs-preflight")
def lfs_preflight_command(
    max_total_bytes: Annotated[int, typer.Option(min=1)] = 5 * 1024 * 1024 * 1024,
    max_file_bytes: Annotated[int, typer.Option(min=1)] = 500 * 1024 * 1024,
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Check Git LFS availability and configured blob size budgets."""
    report = lfs_preflight(
        root.resolve(), max_total_bytes=max_total_bytes, max_file_bytes=max_file_bytes
    )
    typer.echo(
        f"{report.files} blobs, {report.bytes} bytes total, {report.largest_file} bytes largest"
    )
    for error in report.errors:
        typer.echo(error, err=True)
    if report.errors:
        raise typer.Exit(1)


@app.command("fetch-images")
def fetch_images_command(
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Download the Git LFS images displayed by the catalog."""
    try:
        count = fetch_catalog_images(Catalog(root.resolve()))
    except (OSError, ValueError, CalledProcessError) as error:
        message = (
            f"Git LFS pull failed (exit {error.returncode}). Check Git LFS and its remote."
            if isinstance(error, CalledProcessError)
            else str(error)
        )
        typer.echo(message, err=True)
        raise typer.Exit(1) from error
    typer.echo(f"{count} catalog images available")


@app.command("process-images")
def process_images_command(
    root: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Create normalized display images while preserving downloaded originals."""
    catalog = Catalog(root.resolve())
    processor = ImageProcessor(catalog, catalog.root / ".staging" / "image-processing")
    changed = generated = reused = cropped = skipped = 0
    for product in catalog.products():
        result = processor.process(product.assets)
        generated += result.generated
        reused += result.reused
        cropped += result.cropped
        skipped += result.skipped
        if result.assets != product.assets:
            catalog.write_product(product.model_copy(update={"assets": result.assets}))
            changed += 1
    typer.echo(
        f"updated {changed} products; generated {generated}, reused {reused}, "
        f"cropped {cropped}, skipped {skipped} display images"
    )
