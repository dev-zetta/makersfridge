from __future__ import annotations

import argparse
import os
import re
import secrets
import socket
import sqlite3
import sys
from contextlib import suppress
from pathlib import Path

import uvicorn

from makersfridge.release import verify_installed_catalog
from makersfridge_web.app import create_app
from makersfridge_web.catalog import catalog_version
from makersfridge_web.config import DesktopAccess, Settings


def application_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd().resolve()


def state_directory() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    current = base / "makersfridge"
    legacy = base / "makers-supply-catalog"
    return legacy if not current.exists() and legacy.is_dir() else current


def local_secret(directory: Path) -> str:
    path = directory / "secret"
    if path.is_file():
        return path.read_text("ascii").strip()
    directory.mkdir(parents=True, exist_ok=True)
    value = secrets.token_hex(32)
    path.write_text(value + "\n", encoding="ascii")
    with suppress(OSError):
        path.chmod(0o600)
    return value


class DesktopServer(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            print(f"MAKERSFRIDGE_BACKEND_PORT {self.config.port}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the desktop catalog service")
    parser.add_argument("--port", type=int, default=8000, help="Local port, or 0 to select one")
    parser.add_argument("--data-dir", type=Path, default=application_directory())
    parser.add_argument("--state-dir", type=Path, default=state_directory())
    parser.add_argument(
        "--auth-stdin",
        action="store_true",
        required=True,
        help="Read the one-time desktop access token from standard input",
    )
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    token = sys.stdin.readline(66).rstrip("\n")
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        parser.error("Expected a 32-byte hexadecimal desktop token on standard input")

    data_dir = args.data_dir.resolve()
    database = data_dir / "catalog.sqlite"
    assets = data_dir / "assets"
    reference = Path(__file__).with_name("catalog-reference.sqlite")
    reference_only = not (database.is_file() and assets.is_dir())
    if reference_only:
        database = reference
        if not database.is_file():
            parser.error(f"No catalog data or built-in reference database was found in {data_dir}")
    try:
        if not reference_only:
            verify_installed_catalog(data_dir, match_application=not reference.is_file())
        catalog_version(database)
    except (ValueError, sqlite3.Error) as error:
        parser.error(str(error))

    with socket.socket() as listener:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        port = listener.getsockname()[1]
        state = args.state_dir.resolve()
        settings = Settings(
            root=data_dir,
            catalog_db=database,
            state_db=state / "state.sqlite",
            secret_key=local_secret(state),
            secure_cookies=False,
            desktop_access=DesktopAccess(port=port, token=token),
            desktop_reference_only=reference_only,
        )
        DesktopServer(
            uvicorn.Config(
                create_app(settings),
                host="127.0.0.1",
                port=port,
                loop="asyncio",
                http="h11",
                log_level="warning",
                access_log=False,
                proxy_headers=False,
            )
        ).run(sockets=[listener])


if __name__ == "__main__":
    main()
