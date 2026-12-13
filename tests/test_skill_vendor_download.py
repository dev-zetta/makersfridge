from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from importlib import import_module
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from test_agent_catalog import SCRIPT, agent_catalog
from test_vendor_packs import archived_asset

from makersfridge.models import AssetKind, Product, RightsStatus, utc_now
from makersfridge.storage import Catalog
from makersfridge.vendor_packs import DEFAULT_REPOSITORY, REGISTRY_NAME, build_vendor_packs

CONTENT = b"ISO-10303-21;\nENDSEC;\n"
NUMBERED_REGISTRY_NAME = "vendor-registry-v2.json"


@pytest.fixture
def release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, dict[str, bytes], list[str]]:
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    downloader = import_module("vendor_download")
    source = Catalog(tmp_path / "source")
    timestamp = utc_now()
    model = archived_asset(source, "tab.step", CONTENT, AssetKind.MODEL, RightsStatus.LICENSED)
    source.write_product(Product(
        id="official-rack-tab", name="Rack tab", supplier_id="bigtreetech",
        first_seen=timestamp, last_seen=timestamp, assets=[model],
    ))
    output = tmp_path / "release"
    build_vendor_packs(source, output, repository=DEFAULT_REPOSITORY, tag="fixture")
    files = {path.name: path.read_bytes() for path in output.iterdir()}
    files.pop(NUMBERED_REGISTRY_NAME, None)
    requests: list[str] = []

    @contextmanager
    def respond(url: str) -> Iterator[BytesIO]:
        filename = url.rsplit("/", 1)[-1]
        requests.append(filename)
        if filename not in files:
            raise downloader._DownloadNotFound("GitHub vendor download failed (HTTP 404)")
        yield BytesIO(files[filename])

    monkeypatch.setattr(downloader, "_response", respond)
    return downloader, files, requests


def test_fetch_downloads_and_repairs_models_for_normal_search_and_export(
    tmp_path: Path, release: tuple[Any, dict[str, bytes], list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, _, requests = release

    def run(*arguments: str) -> dict[str, Any]:
        assert agent_catalog.main(list(arguments)) == 0
        return json.loads(capsys.readouterr().out)

    listed, = run("vendors")["vendors"]
    assert listed["id"] == "bigtreetech" and listed["asset_bytes"] > 0
    fetch = ("fetch-vendor", "bigtreetech", "--cache", str(tmp_path / "cache"))
    lite = run(*fetch)
    searched, = run("--catalog", lite["catalog"], "search", "rack")["items"]
    assert searched["id"] == "official-rack-tab"
    assert run("--catalog", lite["catalog"], "show", "official-rack-tab")["assets"][0][
        "availability"
    ] == "missing"
    assert not any("assets" in name for name in requests)

    offline = run(*fetch, "--assets")
    receipt = run("--catalog", offline["catalog"], "show", "official-rack-tab")
    model, = receipt["assets"]
    assert model["availability"] == "available"
    assert offline["offline_assets"] and Path(offline["catalog"], "NOTICE.txt").is_file()
    output = tmp_path / "exported"
    run("--catalog", offline["catalog"], "export", "official-rack-tab",
        "--asset-id", model["id"], "--output", str(output))
    manifest = json.loads((output / "manifest.json").read_bytes())
    exported, = manifest["assets"]
    assert (output / exported["package_path"]).read_bytes() == CONTENT
    assert exported["sha256"] == sha256(CONTENT).hexdigest()

    requests.clear()
    assert run(*fetch, "--assets")["cached"]
    assert requests == [NUMBERED_REGISTRY_NAME, REGISTRY_NAME]
    Path(model["local_path"]).unlink()
    repaired = run(*fetch, "--assets")
    assert repaired["catalog"] != offline["catalog"]
    assert Path(repaired["catalog"], model["blob_path"]).read_bytes() == CONTENT
    assert run(*fetch, "--assets")["catalog"] == repaired["catalog"]


def test_numbered_catalog_reports_changelog_and_reuses_legacy_cache(
    tmp_path: Path, release: tuple[Any, dict[str, bytes], list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, files, requests = release

    def run(*arguments: str) -> dict[str, Any]:
        assert agent_catalog.main(list(arguments)) == 0
        return json.loads(capsys.readouterr().out)

    fetch = ("fetch-vendor", "bigtreetech", "--assets", "--cache", str(tmp_path / "cache"))
    legacy = run(*fetch)
    previous, = json.loads(files[REGISTRY_NAME])["vendors"]
    content_id = previous["version"]
    changelog = [
        {"version": 2, "content_id": content_id, "summary": "Updated 1 product."},
        {"version": 1, "content_id": "0" * 64, "summary": "Initial numbered catalog."},
    ]
    files[NUMBERED_REGISTRY_NAME] = json.dumps({
        "schema_version": 2,
        "vendors": [{**previous, "version": 2, "content_id": content_id, "changelog": changelog}],
    }).encode()
    requests.clear()
    numbered, = run("vendors")["vendors"]
    fetched = run(*fetch)
    for data in (numbered, fetched):
        assert data["version"] == 2 and data["changelog"] == changelog
        assert data["content_id"] == legacy["version"] == content_id
    assert fetched["cached"] and fetched["catalog"] == legacy["catalog"]
    assert requests == [NUMBERED_REGISTRY_NAME, NUMBERED_REGISTRY_NAME]


def test_invalid_numbered_registry_does_not_fall_back_to_legacy(
    release: tuple[Any, dict[str, bytes], list[str]], capsys: pytest.CaptureFixture[str],
) -> None:
    _, files, requests = release
    files[NUMBERED_REGISTRY_NAME] = files[REGISTRY_NAME]
    assert agent_catalog.main(["vendors"]) == 1
    assert "Unsupported official vendor registry" in capsys.readouterr().err
    assert requests == [NUMBERED_REGISTRY_NAME]


def test_corrupt_pack_does_not_publish_a_catalog(
    tmp_path: Path, release: tuple[Any, dict[str, bytes], list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, files, _ = release
    name, = (name for name in files if "assets" in name)
    files[name] = bytes([files[name][0] ^ 1]) + files[name][1:]
    cache = tmp_path / "cache"
    code = agent_catalog.main(["fetch-vendor", "bigtreetech", "--assets", "--cache", str(cache)])
    assert code == 1 and "failed size or SHA-256 verification" in capsys.readouterr().err
    assert list(cache.iterdir()) == []


def test_git_release_redirect_does_not_connect_to_another_host(
    release: tuple[Any, dict[str, bytes], list[str]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    downloader, _, _ = release
    monkeypatch.undo()
    response = Mock(status=302)
    response.getheader.return_value = "https://example.org/catalog.zip"
    connection = Mock()
    connection.getresponse.return_value = response
    create_connection = Mock(return_value=connection)
    monkeypatch.setattr(downloader.http.client, "HTTPSConnection", create_connection)
    with (
        pytest.raises(downloader.VendorDownloadError, match="GitHub release hosts"),
        downloader._response(downloader.NUMBERED_REGISTRY_URL),
    ):
        pytest.fail("A redirected response was accepted")
    create_connection.assert_called_once_with("github.com", timeout=30)
