from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from makersfridge import __version__
from makersfridge.release import ReleaseManifest
from makersfridge.release_evidence import verify_acceptance
from makersfridge.storage import snapshot_identity

PLATFORMS = {"linux-x86_64", "windows-x86_64", "macos-x86_64", "macos-arm64"}
MAX_EVIDENCE_BYTES = 1024 * 1024
ACCEPTANCE = "release-validation.json"
VERSION = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
REVIEW_NAME = re.compile(r"release-[A-Za-z0-9._-]+\.json")


def _github(endpoint: str, *args: str) -> bytes:
    return subprocess.run(
        ["gh", "api", endpoint, *args], check=True, stdout=subprocess.PIPE, timeout=60,
    ).stdout


def _object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("Invalid published catalog evidence")
    return value


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Missing published catalog timestamp")
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("Published catalog timestamps require a timezone")
    return timestamp


def _version(tag: str) -> tuple[int, ...]:
    match = VERSION.fullmatch(tag)
    if not match:
        raise ValueError("Reuse requires an earlier stable release tag, such as v1.5.0")
    return tuple(int(part) for part in match.groups())


def _tag_revision(repository: str, tag: str) -> str:
    ref = _object(json.loads(_github(f"repos/{repository}/git/ref/tags/{tag}")))
    target = _object(ref.get("object"))
    if target.get("type") == "tag":
        sha = target.get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Invalid annotated catalog release tag")
        annotation = _object(json.loads(_github(f"repos/{repository}/git/tags/{sha}")))
        target = _object(annotation.get("object"))
    revision = target.get("sha")
    if (
        target.get("type") != "commit"
        or not isinstance(revision, str)
        or not re.fullmatch(r"[0-9a-f]{40}", revision)
    ):
        raise ValueError("Invalid published release tag commit")
    return revision


def _upload(assets: dict[str, Any], name: str) -> dict[str, Any]:
    asset = _object(assets.get(name))
    if (
        asset.get("state") != "uploaded"
        or type(asset.get("id")) is not int
        or type(asset.get("size")) is not int
        or asset["size"] <= 0
        or not isinstance(asset.get("digest"), str)
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"])
    ):
        raise ValueError(f"Published release asset is missing or lacks a verified digest: {name}")
    return asset


def _download(
    repository: str, assets: dict[str, Any], directory: Path, name: str,
) -> Path:
    asset = _upload(assets, name)
    if not 0 < asset["size"] <= MAX_EVIDENCE_BYTES:
        raise ValueError(f"Published catalog evidence exceeds the size limit: {name}")
    content = _github(
        f"repos/{repository}/releases/assets/{asset['id']}",
        "-H", "Accept: application/octet-stream",
    )
    if len(content) != asset["size"] or f"sha256:{hashlib.sha256(content).hexdigest()}" != (
        asset["digest"]
    ):
        raise ValueError(f"Published catalog evidence checksum mismatch: {name}")
    path = directory / name
    path.write_bytes(content)
    return path


def _verify_builds(
    manifest: ReleaseManifest, evidence: dict[str, Any], assets: dict[str, Any],
) -> None:
    if (
        evidence.get("snapshot_id") != manifest.snapshot_id
        or evidence.get("revision") != manifest.revision
    ):
        raise ValueError("Published build evidence does not match the catalog manifest")
    records = evidence.get("platforms")
    if not isinstance(records, list) or len(records) != len(PLATFORMS):
        raise ValueError("Published catalog requires four accepted desktop builds")
    platforms = set()
    archives = set()
    for row in records:
        record = _object(row)
        platform, archive = record.get("platform"), record.get("app_archive")
        if (
            not isinstance(platform, str)
            or not isinstance(archive, str)
            or archive in archives
            or record.get("passed") is not True
            or record.get("version") != manifest.app_version
            or record.get("revision") != manifest.revision
            or record.get("snapshot_id") != manifest.snapshot_id
            or _upload(assets, archive)["digest"] != f"sha256:{record.get('app_sha256')}"
        ):
            raise ValueError("Published desktop build evidence is invalid")
        platforms.add(platform)
        archives.add(archive)
    if platforms != PLATFORMS:
        raise ValueError("Published catalog requires four accepted desktop builds")
    if not manifest.packs or len({pack.name for pack in manifest.packs}) != len(manifest.packs):
        raise ValueError("Published catalog data packs are missing or duplicated")
    for pack in manifest.packs:
        asset = _upload(assets, pack.name)
        if asset["size"] != pack.size or asset["digest"] != f"sha256:{pack.sha256}":
            raise ValueError(f"Published catalog data pack does not match: {pack.name}")


def published_catalog_acceptance(root: Path, repository: str, tag: str) -> dict[str, object]:
    """Verify an unchanged catalog against a published release's original scan evidence."""
    if _version(tag) >= _version(f"v{__version__}"):
        raise ValueError("The catalog must come from an earlier stable release")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("A GitHub owner/repository is required for catalog reuse")

    release = _object(json.loads(_github(f"repos/{repository}/releases/tags/{tag}")))
    if (
        release.get("tag_name") != tag
        or release.get("draft") is not False
        or release.get("prerelease") is not False
    ):
        raise ValueError("Catalog reuse requires a published stable release")
    published_at = _timestamp(release.get("published_at"))
    revision = _tag_revision(repository, tag)
    uploads = release.get("assets")
    if not isinstance(uploads, list):
        raise ValueError("Missing published release assets")
    assets = {}
    for upload in uploads:
        asset = _object(upload)
        name = asset.get("name")
        if not isinstance(name, str) or name in assets:
            raise ValueError("Invalid or duplicate published release asset name")
        assets[name] = asset

    with TemporaryDirectory(prefix="published-catalog-") as temporary:
        directory = Path(temporary)
        manifest_path = _download(repository, assets, directory, "release-manifest.json")
        manifest = ReleaseManifest.model_validate_json(manifest_path.read_bytes())
        if manifest.revision != revision or manifest.app_version != tag[1:]:
            raise ValueError("Published catalog manifest does not match its tag")
        if manifest.snapshot_id != snapshot_identity(root):
            raise ValueError("The current catalog has changed and requires fresh scan evidence")
        evidence_path = _download(repository, assets, directory, "RELEASE-EVIDENCE.json")
        _verify_builds(manifest, _object(json.loads(evidence_path.read_bytes())), assets)

        acceptance_path = _download(repository, assets, directory, ACCEPTANCE)
        acceptance = _object(json.loads(acceptance_path.read_bytes()))
        if acceptance.get("acceptance_policy") == "reviewed-live-changes":
            review = acceptance.get("reviewed_changes_receipt")
            if not isinstance(review, str) or review == ACCEPTANCE or not REVIEW_NAME.fullmatch(
                review
            ):
                raise ValueError("Invalid published catalog review receipt name")
            _download(repository, assets, directory, review)
        verified_at = _timestamp(acceptance.get("verified_at"))
        if verified_at > published_at:
            raise ValueError("The catalog scan evidence postdates publication")
        verify_acceptance(root, acceptance_path, at=verified_at)
        scan = _object(acceptance.get("repeat_sync"))
        return {
            "schema_version": 3,
            "acceptance_policy": "reused-published-snapshot",
            "snapshot_id": manifest.snapshot_id,
            "source": {
                "repository": repository,
                "tag": tag,
                "revision": revision,
                "published_at": published_at.isoformat(),
                "manifest_digest": assets["release-manifest.json"]["digest"],
                "build_evidence_digest": assets["RELEASE-EVIDENCE.json"]["digest"],
                "scan_evidence_digest": assets[ACCEPTANCE]["digest"],
            },
            "scan_completed_at": _timestamp(scan.get("completed_at")).isoformat(),
            "scan_verified_at": verified_at.isoformat(),
        }
