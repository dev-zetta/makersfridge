#!/usr/bin/env python3
"""Find, fetch and export catalog references or import a model into Maker's Fridge."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import warnings
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

LFS_HEADER = b"version https://git-lfs.github.com/spec/v1"
REGIONS = ("us", "eu", "uk", "ca", "au", "jp", "kr", "asia")
MODEL_EXTENSIONS = {".3mf", ".step", ".stl", ".stp"}
MAX_MODEL_SIZE = 32 * 1024 * 1024
MAX_IMPORT_RESPONSE = 16 * 1024
WINDOWS_DEVICE_NAMES = {
    "CON",
    "CONIN$",
    "CONOUT$",
    "PRN",
    "AUX",
    "NUL",
    *(f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "123456789¹²³"),
}


class CatalogError(ValueError):
    """A catalog or library operation could not be completed."""


def _provenance(row: dict[str, Any]) -> dict[str, Any]:
    row["provenance"] = {
        "kind": row.pop("provenance_kind"),
        "reference": row.pop("provenance_reference"),
        "source_url": row.pop("source_url"),
    }
    return row


def _sqlite_products(path: Path) -> list[dict[str, Any]]:
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA query_only=ON")
        products = []
        for raw in connection.execute("SELECT * FROM products ORDER BY id"):
            product = dict(raw)
            for key in list(product):
                if key.endswith("_json"):
                    product[key[:-5]] = json.loads(product.pop(key))
            product["active"] = bool(product["active"])
            for table in (
                "assets",
                "offers",
                "variants",
                "measurements",
                "source_tables",
                "box_contents",
                "related_links",
                "category_assignments",
                "aliases",
                "specifications",
            ):
                rows = []
                for result in connection.execute(
                    f"SELECT * FROM {table} WHERE product_id=? ORDER BY rowid",  # noqa: S608
                    (product["id"],),
                ):
                    row = dict(result)
                    row.pop("product_id")
                    row.pop("position", None)
                    for key in list(row):
                        if key.endswith("_json"):
                            value = row.pop(key)
                            row[key[:-5]] = json.loads(value) if value else None
                    if "provenance_kind" in row:
                        _provenance(row)
                    for key in ("available", "listed"):
                        if row.get(key) is not None:
                            row[key] = bool(row[key])
                    if table == "category_assignments":
                        row["id"] = row.pop("category_id")
                    elif table == "aliases":
                        row["product_id"] = row.pop("source_product_id")
                    rows.append(row)
                product[table] = rows
            product["specifications"] = {
                row["name"]: row["value"] for row in product["specifications"]
            }
            products.append(product)
        return products
    finally:
        connection.close()


def _contained_path(path: Path, directory: Path) -> Path:
    try:
        resolved = path.resolve()
    except RuntimeError as error:
        raise CatalogError("Unsafe catalog path") from error
    if not resolved.is_relative_to(directory):
        raise CatalogError("Unsafe catalog path")
    return resolved


def load_catalog(path: Path) -> tuple[Path, list[dict[str, Any]]]:
    """Return the asset root and products without modifying any catalog files."""
    path = path.expanduser().resolve()
    if path.is_dir():
        if (path / "data" / "products").is_dir():
            root, products_dir = path, path / "data" / "products"
        elif path.name == "products" and path.parent.name == "data":
            root, products_dir = path.parent.parent, path
        elif (path / "catalog.sqlite").is_file():
            database = _contained_path(path / "catalog.sqlite", path)
            return path, _sqlite_products(database)
        else:
            raise CatalogError(
                "Expected a checkout with data/products/ or a portable catalog.sqlite"
            )
        products_dir = _contained_path(products_dir, products_dir)
        products = []
        for entry in sorted(products_dir.glob("*.json")):
            file = _contained_path(entry, products_dir)
            if not file.is_file():
                raise CatalogError(f"Expected a regular product JSON file: {entry.name}")
            products.append(json.loads(file.read_text("utf-8")))
        if any(
            not isinstance(product, dict)
            or not isinstance(product.get("id"), str)
            or not isinstance(product.get("name"), str)
            for product in products
        ):
            raise CatalogError("Product JSON must contain an object with string id and name fields")
        return root, products
    if path.is_file():
        return path.parent, _sqlite_products(path)
    raise CatalogError(f"Catalog was not found: {path}")


def _asset_path(root: Path, asset: dict[str, Any]) -> Path | None:
    raw = asset.get("blob_path")
    if not raw:
        return None
    # Apply portable relative-path rules, including on hosts that accept colons.
    if not isinstance(raw, str) or any(char in raw for char in ("\\", ":", "\x00")):
        raise CatalogError("Unsafe asset path")
    relative = Path(raw)
    if relative.is_absolute() or ".." in relative.parts:
        raise CatalogError("Unsafe asset path")
    for asset_dir in (Path("data/blobs"), Path("assets"), Path("vendor-assets")):
        if relative != asset_dir and relative.is_relative_to(asset_dir):
            return _contained_path(root / relative, root / asset_dir)
    raise CatalogError("Unsafe asset path")


def inspect_asset(root: Path, asset: dict[str, Any]) -> dict[str, Any]:
    result = dict(asset)
    result.update(availability="missing", local_path=None)
    if asset.get("rejection_reason"):
        result["availability"] = "rejected"
        return result
    try:
        path = _asset_path(root, asset)
    except CatalogError:
        result["availability"] = "unsafe_path"
        return result
    if path is not None and path.is_file():
        with path.open("rb") as stream:
            pointer = stream.read(len(LFS_HEADER)).startswith(LFS_HEADER)
        result.update(availability="lfs_pointer" if pointer else "available", local_path=str(path))
    return result


def _search_text(product: dict[str, Any]) -> str:
    fields = (
        "id",
        "name",
        "description_text",
        "part_numbers",
        "skus",
        "categories",
        "tags",
        "specifications",
        "measurements",
        "variants",
        "box_contents",
    )
    return " ".join(
        json.dumps(product.get(key, ""), ensure_ascii=False) for key in fields
    ).casefold()


def search(
    products: list[dict[str, Any]], query: str, limit: int, region: str | None
) -> dict[str, Any]:
    terms = query.casefold().split()
    matches = []
    for product in products:
        if not product.get("active", True):
            continue
        offers = product.get("offers", [])
        variants = product.get("variants", [])
        if region:
            reference = (
                product.get("supplier_id", "bambu-lab") != "bambu-lab"
                and not offers
                and not variants
            )
            offers = [offer for offer in offers if offer["region"] == region]
            variants = [variant for variant in variants if variant["region"] == region]
            if not reference and not offers and not variants:
                continue
        text = _search_text(product)
        if all(term in text for term in terms):
            matches.append(
                {
                    "id": product["id"],
                    "name": product["name"],
                    "part_numbers": product.get("part_numbers", []),
                    "skus": product.get("skus", []),
                    "offers": offers,
                    "variants": variants,
                }
            )
    matches.sort(key=lambda item: (item["name"].casefold(), item["id"]))
    return {"items": matches[:limit], "total": len(matches), "limit": limit}


def show(root: Path, product: dict[str, Any]) -> dict[str, Any]:
    return {
        **product,
        "assets": [inspect_asset(root, asset) for asset in product.get("assets", [])],
    }


def _safe_segment(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", value).strip(" .")
    value = value.encode("utf-8")[:180].decode("utf-8", errors="ignore").rstrip(" .") or "file"
    if value.partition(".")[0].rstrip(" ").upper() in WINDOWS_DEVICE_NAMES:
        value = "_" + value
    return value


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def export_assets(
    root: Path,
    product: dict[str, Any],
    asset_ids: list[str],
    output: Path,
) -> dict[str, Any]:
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise CatalogError(f"Output already exists: {output}")
    if not output.parent.is_dir():
        raise CatalogError(f"Output parent directory does not exist: {output.parent}")
    assets = {asset["id"]: asset for asset in product.get("assets", [])}
    selected = []
    for asset_id in dict.fromkeys(asset_ids):
        if asset_id not in assets:
            raise CatalogError(f"Unknown asset: {asset_id}")
        asset = assets[asset_id]
        status = inspect_asset(root, asset)
        if status["availability"] != "available":
            raise CatalogError(f"Asset {asset_id} is {status['availability']}")
        if not re.fullmatch(r"[0-9a-f]{64}", str(asset.get("sha256", ""))):
            raise CatalogError(f"Asset {asset_id} has no valid SHA-256 to verify")
        if type(asset.get("size")) is not int or asset["size"] < 0:
            raise CatalogError(f"Asset {asset_id} has no valid size to verify")
        selected.append(asset)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output.name}-", dir=output.parent))
    try:
        entries = []
        for index, asset in enumerate(selected, 1):
            relative = (
                Path("assets")
                / f"{index:03d}-{_safe_segment(asset['id'])}"
                / _safe_segment(asset["original_filename"])
            )
            destination = temporary / relative
            destination.parent.mkdir(parents=True)
            source = _asset_path(root, asset)
            if source is None or not source.is_file():
                raise CatalogError(f"Asset {asset['id']} is missing")
            digest = hashlib.sha256()
            size = 0
            with source.open("rb") as incoming, destination.open("xb") as outgoing:
                if incoming.read(len(LFS_HEADER)).startswith(LFS_HEADER):
                    raise CatalogError(f"Asset {asset['id']} is lfs_pointer")
                incoming.seek(0)
                while chunk := incoming.read(1024 * 1024):
                    size += len(chunk)
                    if size > asset["size"]:
                        raise CatalogError(f"Asset {asset['id']} failed size verification")
                    digest.update(chunk)
                    outgoing.write(chunk)
            if digest.hexdigest() != asset["sha256"] or size != asset["size"]:
                raise CatalogError(f"Asset {asset['id']} failed SHA-256 or size verification")
            entries.append({**asset, "package_path": relative.as_posix(), "verified": True})
        manifest = {
            "format": "makersfridge-cad",
            "schema_version": 1,
            "product_id": product["id"],
            "assets": entries,
        }
        _write_json(temporary / "product.json", product)
        _write_json(temporary / "manifest.json", manifest)
        # Recheck immediately before promotion, including dangling symlinks.
        if output.exists() or output.is_symlink():
            raise CatalogError(f"Output already exists: {output}")
        temporary.rename(output)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return {
        "output": str(output),
        "product_id": product["id"],
        "files": len(entries),
        "manifest": str(output / "manifest.json"),
    }


def _import_connection(app_url: str) -> http.client.HTTPConnection:
    if any(character.isspace() or ord(character) < 32 for character in app_url):
        raise CatalogError("Enter the Maker's Fridge app origin")
    try:
        origin = urlsplit(app_url)
        hostname, port = origin.hostname, origin.port
    except ValueError:
        raise CatalogError("Enter the Maker's Fridge app origin") from None
    if (
        not hostname
        or origin.username is not None
        or origin.path not in ("", "/")
        or origin.query
        or origin.fragment
    ):
        raise CatalogError("Enter the Maker's Fridge app origin")
    if origin.scheme == "https":
        try:
            return http.client.HTTPSConnection(
                hostname.encode("idna").decode("ascii"), port, timeout=60
            )
        except UnicodeError:
            raise CatalogError("Enter a valid Maker's Fridge hostname") from None
    if origin.scheme == "http":
        try:
            if ipaddress.ip_address(hostname).is_loopback:
                return http.client.HTTPConnection(hostname, port, timeout=60)
        except ValueError:
            pass
    raise CatalogError("Use HTTPS or a literal HTTP loopback address for the app")


def _import_token() -> str:
    token = os.environ.get("MAKERSFRIDGE_IMPORT_TOKEN")
    if token is None:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass("Maker's Fridge one-time import token: ")
        except (EOFError, getpass.GetPassWarning):
            raise CatalogError(
                "Provide the one-time token through MAKERSFRIDGE_IMPORT_TOKEN "
                "or run the command in an interactive terminal"
            ) from None
    token = token.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise CatalogError("Enter a valid Maker's Fridge one-time import token")
    return token


def _check_import_status(status: int) -> None:
    if status == 201:
        return
    reasons = {
        400: "The app did not accept the model upload form",
        401: "The one-time import token is invalid, expired or already used",
        403: "This app did not authorize the import",
        404: "This app does not expose the CAD import endpoint",
        409: "The import conflicts with the model library's current state",
        413: "The file exceeds the app's file size or storage limit",
        415: "The app rejected the CAD file format",
        422: "The app could not validate the CAD file or its metadata",
        429: "The app is busy with other model imports",
        503: "The app is temporarily unavailable for model imports",
    }
    if 300 <= status < 400:
        raise CatalogError("The app redirected the import. Use its final origin")
    raise CatalogError(reasons.get(status, f"The app rejected the import (HTTP {status})"))


def import_model(app_url: str, file_path: Path, name: str, description: str) -> dict[str, Any]:
    connection = _import_connection(app_url)
    name, description = name.strip(), description.strip()
    if len(name) > 120 or len(description) > 2000:
        raise CatalogError("Use up to 120 characters for the name and 2,000 for the description")
    file_path = file_path.expanduser()
    filename = file_path.name
    if file_path.suffix.lower() not in MODEL_EXTENSIONS:
        raise CatalogError("Choose a STEP, STP, STL or 3MF file")
    if re.search(r'[\x00-\x1f\x7f\ud800-\udfff"\\]', filename) or len(filename.encode()) > 255:
        raise CatalogError("Choose a portable CAD filename of at most 255 UTF-8 bytes")
    if not file_path.is_file():
        raise CatalogError(f"CAD file was not found: {file_path}")
    with file_path.open("rb") as source:
        content = source.read(MAX_MODEL_SIZE + 1)
    if not 0 < len(content) <= MAX_MODEL_SIZE:
        raise CatalogError("The CAD file must contain data and be at most 32 MiB")
    if content.startswith(LFS_HEADER):
        raise CatalogError("Hydrate the Git LFS file before importing")

    boundary = f"makersfridge-{secrets.token_hex(16)}"
    fields = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
        for key, value in (("name", name), ("description", description))
    )
    try:
        opening = (
            f'{fields}--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
        ).encode()
    except UnicodeError:
        raise CatalogError("Enter a name and description in Unicode text") from None
    closing = f"\r\n--{boundary}--\r\n".encode()
    token = _import_token()
    try:
        connection.request(
            "POST",
            "/api/models/import",
            body=(opening, content, closing),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(opening) + len(content) + len(closing)),
            },
        )
        with connection.getresponse() as response:
            _check_import_status(response.status)
            payload = response.read(MAX_IMPORT_RESPONSE + 1)
    except (OSError, http.client.HTTPException, UnicodeError):
        raise CatalogError(
            "Could not confirm the import. Check the app's model library before retrying"
        ) from None
    finally:
        connection.close()

    try:
        result = json.loads(payload) if len(payload) <= MAX_IMPORT_RESPONSE else None
    except (UnicodeError, json.JSONDecodeError):
        result = None
    if (
        not isinstance(result, dict)
        or not all(isinstance(result.get(key), str) for key in ("id", "name", "filename"))
        or not re.fullmatch(r"[a-f0-9]{32}", result["id"])
        or result.get("url") != f"/models/{result['id']}"
        or result.get("sha256") != hashlib.sha256(content).hexdigest()
        or result.get("size") != len(content)
        or result.get("published") is not False
    ):
        raise CatalogError(
            "The app returned an unexpected receipt. Check the model library before retrying"
        )
    return {
        key: result[key] for key in ("id", "name", "filename", "sha256", "size", "url", "published")
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--catalog", type=Path, help="Checkout or portable data path for search, show or export"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    search_parser = commands.add_parser(
        "search", help="Search active products with literal AND terms"
    )
    search_parser.add_argument("query")
    search_parser.add_argument("--limit", type=int, default=10)
    search_parser.add_argument("--region", choices=REGIONS)
    show_parser = commands.add_parser("show", help="Show metadata and local file availability")
    show_parser.add_argument("product_id")
    export_parser = commands.add_parser(
        "export", help="Copy selected verified files to a new directory"
    )
    export_parser.add_argument("product_id")
    export_parser.add_argument("--asset-id", action="append", required=True)
    export_parser.add_argument("--output", type=Path, required=True)
    import_parser = commands.add_parser("import", help="Import a CAD file as a private model draft")
    import_parser.add_argument("file", type=Path)
    import_parser.add_argument("--app-url", required=True, help="Maker's Fridge app origin")
    import_parser.add_argument("--name", default="")
    import_parser.add_argument("--description", default="")
    commands.add_parser("vendors", help="List official vendor catalogs and download sizes")
    fetch_parser = commands.add_parser("fetch-vendor", help="Download and verify a vendor catalog")
    fetch_parser.add_argument("vendor_id")
    fetch_parser.add_argument("--assets", action="store_true", help="Include offline files")
    fetch_parser.add_argument("--cache", type=Path, help="Vendor catalog cache directory")
    args = parser.parse_args(argv)
    if args.command in {"search", "show", "export"} and args.catalog is None:
        parser.error("--catalog is required for search, show and export")
    try:
        if args.command == "import":
            result = import_model(args.app_url, args.file, args.name, args.description)
        elif args.command in {"vendors", "fetch-vendor"}:
            from vendor_download import VendorDownloadError, fetch_vendor, list_vendors

            try:
                result = (
                    list_vendors() if args.command == "vendors"
                    else fetch_vendor(args.vendor_id, args.cache, assets=args.assets)
                )
            except VendorDownloadError as error:
                raise CatalogError(str(error)) from error
        else:
            root, products = load_catalog(args.catalog)
            if args.command == "search":
                if args.limit < 1:
                    raise CatalogError("Limit must be at least 1")
                result = search(products, args.query, args.limit, args.region)
            else:
                product = next((item for item in products if item["id"] == args.product_id), None)
                if product is None:
                    raise CatalogError(f"Product was not found: {args.product_id}")
                result = (
                    show(root, product)
                    if args.command == "show"
                    else export_assets(
                        root,
                        product,
                        args.asset_id,
                        args.output,
                    )
                )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (
        CatalogError,
        OSError,
        sqlite3.Error,
        json.JSONDecodeError,
        KeyError,
        TypeError,
    ) as error:
        print(f"catalog: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
