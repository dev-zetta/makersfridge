import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from makersfridge import published_catalog
from makersfridge.config import STORES
from makersfridge.release_evidence import verify_acceptance
from makersfridge.storage import snapshot_identity

REPOSITORY = "owner/repo"
TAG = "v1.5.0"
REVISION = "a" * 40


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    snapshot = snapshot_identity(tmp_path)
    scanned = datetime.now(UTC) - timedelta(days=30)
    scan = {
        "started_at": scanned.isoformat(),
        "completed_at": scanned.isoformat(),
        "metadata_only": False,
        "regions": [{"region": region, "success": True, "products_seen": 1} for region in STORES],
        "products_written": 1,
        "assets_downloaded": 0,
        "assets_rejected": 0,
        "bytes_downloaded": 0,
    }
    release_payload = {
        "tag_name": TAG, "draft": False, "prerelease": False,
        "published_at": (scanned + timedelta(days=1)).isoformat(), "assets": [],
    }
    manifest = {
        "schema_version": 1, "snapshot_id": snapshot, "revision": REVISION,
        "app_version": TAG[1:], "data_manifest_sha256": "b" * 64, "packs": [],
    }
    evidence = {"snapshot_id": snapshot, "revision": REVISION, "platforms": []}
    acceptance = {
        "schema_version": 2, "acceptance_policy": "reviewed-live-changes",
        "snapshot_id": snapshot, "verified_at": scanned.isoformat(),
        "full_blob_validation": True, "unchanged_repeat": False,
        "reviewed_changes_receipt": "release-review.json",
        "scan_options": {"metadata_only": False, "dry_run": False, "max_products": None},
        "repeat_sync": scan,
    }
    review = {
        "schema_version": 1, "snapshot_id": snapshot, "full_blob_validation": True,
        "database_reproducible": True, "asset_records_unchanged": True,
        "canonical_fields_changed": {"variants": 1},
        "reviewed_variant_changes": [
            {"product": "part", "fields": {"available": {"before": True, "after": False}}},
        ],
    }
    data = b"data-pack"
    pack = f"makersfridge-data-{TAG[1:]}-001.zip"
    manifest["packs"].append({"name": pack, "sha256": sha256(data).hexdigest(), "size": len(data)})
    files: dict[str, Any] = {
        "release-manifest.json": manifest, "RELEASE-EVIDENCE.json": evidence,
        "release-validation.json": acceptance, acceptance["reviewed_changes_receipt"]: review,
        pack: data,
    }
    for platform in sorted(published_catalog.PLATFORMS):
        app = f"{platform}.zip"
        files[app] = app.encode()
        evidence["platforms"].append({
            "platform": platform, "snapshot_id": snapshot, "revision": REVISION, "version": TAG[1:],
            "app_archive": app, "app_sha256": sha256(files[app]).hexdigest(), "passed": True,
        })
    acceptance["reviewed_changes_sha256"] = sha256(json.dumps(review).encode()).hexdigest()

    def contents(name: str) -> bytes:
        value = files[name]
        return value if isinstance(value, bytes) else json.dumps(value).encode()

    tag_object = {"type": "commit", "sha": REVISION}

    def github(endpoint: str, *args: str) -> bytes:
        if endpoint == f"repos/{REPOSITORY}/releases/tags/{TAG}":
            release_payload["assets"] = [
                {
                    "id": index, "name": name, "state": "uploaded", "size": len(contents(name)),
                    "digest": "sha256:" + sha256(contents(name)).hexdigest(),
                }
                for index, name in enumerate(files, 1)
            ]
            return json.dumps(release_payload).encode()
        if endpoint == f"repos/{REPOSITORY}/git/ref/tags/{TAG}":
            return json.dumps({"object": tag_object}).encode()
        assert args == ("-H", "Accept: application/octet-stream")
        asset = release_payload["assets"][int(endpoint.rsplit("/", 1)[1]) - 1]
        if asset["name"] == "release-validation.json" and "tamper" in release_payload:
            return b"tampered"
        return contents(asset["name"])

    monkeypatch.setattr(published_catalog, "_github", github)
    return {
        "release": release_payload, "manifest": manifest, "evidence": evidence,
        "acceptance": acceptance,
        "review": review, "scan": scan, "tag_object": tag_object, "files": files,
    }


def test_reuse_pins_unchanged_snapshot_and_preserves_original_scan_date(
    tmp_path: Path, source: dict[str, Any],
) -> None:
    proof = published_catalog.published_catalog_acceptance(tmp_path, REPOSITORY, TAG)
    origin = proof["source"]
    assert isinstance(origin, dict) and origin["revision"] == REVISION
    assert proof["snapshot_id"] == source["manifest"]["snapshot_id"]
    assert proof["acceptance_policy"] == "reused-published-snapshot"
    assert proof["scan_completed_at"] == source["scan"]["completed_at"]
    assert proof["scan_verified_at"] == source["acceptance"]["verified_at"]

    for name in ("release-validation.json", "release-review.json"):
        (tmp_path / name).write_text(json.dumps(source["files"][name]))
    with pytest.raises(ValueError, match="stale"):
        verify_acceptance(tmp_path, tmp_path / "release-validation.json")


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("changed", "requires fresh"),
        ("draft", "published stable"),
        ("prerelease", "published stable"),
        ("tag", "does not match its tag"),
        ("platform", "desktop build evidence"),
        ("blob_digest", "checksum mismatch"),
        ("review", "checksum mismatch"),
        ("invalid_scan", "stale, incomplete"),
        ("chained", "stale, incomplete"),
        ("packs", "data pack does not match"),
        ("postdated", "postdates publication"),
    ],
)
def test_bad_provenance_refuses_reuse(
    tmp_path: Path, source: dict[str, Any], failure: str, message: str,
) -> None:
    if failure == "changed":
        config = tmp_path / "config"
        config.mkdir()
        (config / "rules.json").write_text("{}")
    elif failure in {"draft", "prerelease"}:
        source["release"][failure] = True
    elif failure == "tag":
        source["tag_object"]["sha"] = "b" * 40
    elif failure == "platform":
        source["evidence"]["platforms"][0]["passed"] = False
    elif failure == "blob_digest":
        source["release"]["tamper"] = True
    elif failure == "review":
        source["review"]["canonical_fields_changed"]["variants"] = 2
    elif failure == "invalid_scan":
        source["scan"]["regions"][0]["success"] = False
    elif failure == "chained":
        source["acceptance"]["acceptance_policy"] = "reused-published-snapshot"
    elif failure == "packs":
        source["manifest"]["packs"][0]["size"] += 1
    elif failure == "postdated":
        source["release"]["published_at"] = "2001-01-01T00:00:00Z"
    with pytest.raises(ValueError, match=message):
        published_catalog.published_catalog_acceptance(tmp_path, REPOSITORY, TAG)
