#!/usr/bin/env python3
"""Extract the delivered app and data packs, then run its real Electron smoke test."""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from http.client import HTTPConnection
from pathlib import Path

from makersfridge.storage import atomic_write
from makersfridge.validation import sha256_file


def check_first_launch(port: int, token: str) -> None:
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        connection.request("GET", "/", headers=headers)
        response = connection.getresponse()
        target = response.getheader("Location")
        response.read()
        if response.status != 303 or target != "/settings/catalogs?setup=1":
            raise RuntimeError(f"app-only startup did not open vendor setup ({response.status})")
        connection.request("GET", target, headers=headers)
        response = connection.getresponse()
        if response.status != 200 or b"Choose vendor catalogs" not in response.read():
            raise RuntimeError(f"vendor setup is unavailable ({response.status})")
    finally:
        connection.close()


def check_backend(installed: Path, *, app_only: bool = False) -> None:
    if sys.platform == "darwin":
        backend = next(installed.glob("*.app/Contents/Resources/backend/makersfridge-backend"))
    else:
        backend = (
            installed
            / "resources/backend"
            / ("makersfridge-backend.exe" if sys.platform == "win32" else "makersfridge-backend")
        )
    token = secrets.token_hex(32)
    with (
        tempfile.TemporaryDirectory(prefix="backend-state-Ž-") as state,
        tempfile.TemporaryFile() as log,
        (Path(state) / "startup").open("wb") as startup,
    ):
        service = subprocess.Popen(
            [
                str(backend),
                "--port",
                "0",
                "--auth-stdin",
                "--data-dir",
                str(installed),
                "--state-dir",
                state,
            ],
            stdin=subprocess.PIPE,
            stdout=startup,
            stderr=log,
        )
        try:
            assert service.stdin is not None
            service.stdin.write(f"{token}\n".encode("ascii"))
            service.stdin.close()
            port: int | None = None
            for _ in range(1200):
                if service.poll() is not None:
                    break
                if port is None:
                    output = Path(startup.name).read_text(encoding="ascii")
                    signal = re.search(r"^MAKERSFRIDGE_BACKEND_PORT ([1-9]\d{0,4})$", output, re.M)
                    if signal:
                        port = int(signal[1])
                    else:
                        time.sleep(0.1)
                        continue
                try:
                    request = urllib.request.Request(f"http://127.0.0.1:{port}/healthz")
                    request.add_unredirected_header("Authorization", f"Bearer {token}")
                    with urllib.request.urlopen(request, timeout=1):
                        if app_only:
                            check_first_launch(port, token)
                        print("packaged sidecar preflight passed", flush=True)
                        return
                except OSError:
                    time.sleep(0.1)
            log.seek(0)
            detail = log.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"packaged sidecar did not start: {detail[-16000:]}")
        finally:
            if service.poll() is None:
                service.terminate()
            service.wait(timeout=15)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-archive", type=Path, required=True)
    parser.add_argument("--packs", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="catalog-installed-") as temporary:
        installed = Path(temporary)
        if args.app_archive.suffix == ".zip":
            with zipfile.ZipFile(args.app_archive) as archive:
                archive.extractall(installed)
        else:
            with tarfile.open(args.app_archive) as archive:
                archive.extractall(installed, filter="data")
        # A fresh app must start without any shared catalog packs or network access.
        check_backend(installed, app_only=True)
        subprocess.run(
            [
                sys.executable,
                str(root / "scripts/verify-release-data.py"),
                "--packs",
                str(args.packs.resolve()),
                "--destination",
                str(installed),
            ],
            check=True,
        )
        build = json.loads((installed / "app-build.json").read_text("utf-8"))
        data = json.loads((installed / "catalog-manifest.json").read_text("utf-8"))
        if build["revision"] != data["revision"] or build["version"] != data["app_version"]:
            raise ValueError("app and catalog were built from different revisions")
        check_backend(installed)
        if sys.platform == "darwin":
            executable = next(installed.glob("*.app/Contents/MacOS/*"))
        else:
            executable = installed / (
                "makersfridge.exe" if sys.platform == "win32" else "makersfridge"
            )
        subprocess.run(
            [
                "node",
                "node_modules/@playwright/test/cli.js",
                "test",
                "--config",
                "desktop.playwright.config.ts",
            ],
            cwd=root / "apps/catalog-web/frontend",
            env={**os.environ, "E2E_DESKTOP_EXECUTABLE": str(executable)},
            check=True,
        )

        atomic_write(
            root / "apps/catalog-web/frontend/test-results/desktop/validation.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "passed": True,
                    "version": build["version"],
                    "revision": build["revision"],
                    "platform": build["platform"],
                    "graphics": "software-swangle"
                    if os.environ.get("E2E_DESKTOP_SOFTWARE_GPU") == "1"
                    else "default",
                    "snapshot_id": data["snapshot_id"],
                    "app_archive": args.app_archive.name,
                    "app_sha256": sha256_file(args.app_archive),
                    "checks": [
                        "app-only vendor setup",
                        "offline launch",
                        "search",
                        "STL",
                        "3MF",
                        "Unicode exports",
                        "list persistence",
                        "model library persistence",
                        "custom catalog persistence",
                        "sidecar shutdown",
                    ],
                },
                indent=2,
            )
            + "\n",
        )


if __name__ == "__main__":
    main()
