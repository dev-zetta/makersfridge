from __future__ import annotations

import re
import sqlite3
from datetime import timedelta
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import TypedDict, cast
from uuid import uuid4

from makersfridge.model_files import ModelFileError, ModelFileTooLarge, validate_model_file
from makersfridge_web.security import now, token
from makersfridge_web.state import connect

MODEL_LIBRARY_QUOTA = 512 * 1024 * 1024
IMPORT_TOKEN_LIFETIME = timedelta(minutes=15)
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


class LibraryModel(TypedDict):
    id: str
    owner_id: str
    title: str
    description: str
    filename: str
    format: str
    media_type: str
    size: int
    sha256: str
    created_at: str
    published_at: str | None


class ModelLibraryError(ValueError):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


def create_import_token(path: Path, owner_id: str) -> str:
    raw = token()
    expires_at = (now() + IMPORT_TOKEN_LIFETIME).isoformat()
    with connect(path) as connection, connection:
        connection.execute(
            """INSERT INTO model_import_tokens(owner_id, token_digest, expires_at) VALUES (?, ?, ?)
               ON CONFLICT(owner_id) DO UPDATE SET
               token_digest = excluded.token_digest, expires_at = excluded.expires_at""",
            (owner_id, sha256(raw.encode()).hexdigest(), expires_at),
        )
    return raw


def _token_owner(connection: sqlite3.Connection, digest: str) -> str | None:
    row = connection.execute(
        """SELECT owner_id FROM model_import_tokens
           JOIN users ON users.id = model_import_tokens.owner_id
           WHERE token_digest = ? AND expires_at > ? AND users.active = 1""",
        (digest, now().isoformat()),
    ).fetchone()
    return str(row["owner_id"]) if row else None


def import_token_owner(path: Path, raw_token: str) -> str | None:
    if not TOKEN_PATTERN.fullmatch(raw_token):
        return None
    with connect(path) as connection:
        return _token_owner(connection, sha256(raw_token.encode()).hexdigest())


def import_model(
    path: Path,
    owner_id: str,
    filename: str,
    content: bytes,
    *,
    title: str = "",
    description: str = "",
    import_token: str | None = None,
) -> LibraryModel:
    try:
        asset = validate_model_file(filename, content)
    except ModelFileTooLarge as error:
        raise ModelLibraryError(str(error), 413) from error
    except ModelFileError as error:
        raise ModelLibraryError(str(error)) from error

    title = title.strip() or PurePosixPath(asset.filename).stem[:120]
    description = description.strip()
    if len(title) > 120 or not title.isprintable():
        raise ModelLibraryError("Enter a title of up to 120 characters.")
    if len(description) > 2000 or any(
        not character.isprintable() and character not in "\r\n\t" for character in description
    ):
        raise ModelLibraryError("Enter a description of up to 2,000 characters.")
    model: LibraryModel = {
        "id": uuid4().hex,
        "owner_id": owner_id,
        "title": title,
        "description": description,
        "filename": asset.filename,
        "format": asset.format,
        "media_type": asset.media_type,
        "size": asset.size,
        "sha256": asset.sha256,
        "created_at": now().isoformat(),
        "published_at": None,
    }

    with connect(path) as connection, connection:
        # Serialize quota checks and token consumption with the model insert.
        connection.execute("BEGIN IMMEDIATE")
        if import_token is not None:
            digest = sha256(import_token.encode()).hexdigest()
            if _token_owner(connection, digest) != owner_id:
                raise ModelLibraryError("The import code is invalid or has expired.", 401)
            connection.execute("DELETE FROM model_import_tokens WHERE token_digest = ?", (digest,))
        elif not connection.execute(
            "SELECT 1 FROM users WHERE id = ? AND active = 1", (owner_id,)
        ).fetchone():
            raise ModelLibraryError("This account cannot import models.", 403)
        size = connection.execute(
            "SELECT COALESCE(SUM(size), 0) FROM library_models WHERE owner_id = ?", (owner_id,)
        ).fetchone()[0]
        if size + asset.size > MODEL_LIBRARY_QUOTA:
            raise ModelLibraryError("Your model library is full. The limit is 512 MiB.", 413)
        connection.execute(
            """INSERT INTO library_models
               (id, owner_id, title, description, filename, format, media_type, size, sha256,
                created_at, published_at)
               VALUES (:id, :owner_id, :title, :description, :filename, :format, :media_type,
                       :size, :sha256, :created_at, :published_at)""",
            dict(model),
        )
        connection.execute(
            "INSERT INTO library_model_files(model_id, data) VALUES (?, ?)", (model["id"], content)
        )
    return model


def list_models(
    path: Path,
    owner_id: str | None,
    *,
    published: bool,
    query: str = "",
    limit: int = 51,
    offset: int = 0,
) -> list[LibraryModel]:
    if not published and owner_id is None:
        return []
    scope = "published_at IS NOT NULL" if published else "owner_id = ?"
    order = "published_at" if published else "created_at"
    filters: list[str] = [] if published else [cast(str, owner_id)]
    search = query.strip().casefold()
    with connect(path) as connection:
        connection.create_function("casefold", 1, str.casefold, deterministic=True)
        rows = connection.execute(
            f"""SELECT * FROM library_models WHERE {scope}
                AND (? = '' OR instr(casefold(title), ?) > 0 OR instr(casefold(filename), ?) > 0
                     OR instr(casefold(description), ?) > 0)
                ORDER BY {order} DESC, id DESC LIMIT ? OFFSET ?""",
            (*filters, search, search, search, search, min(max(1, limit), 101), max(0, offset)),
        ).fetchall()
    return [cast(LibraryModel, dict(row)) for row in rows]


def get_model(path: Path, model_id: str, owner_id: str | None) -> LibraryModel | None:
    with connect(path) as connection:
        row = connection.execute(
            """SELECT * FROM library_models WHERE id = ?
               AND (published_at IS NOT NULL OR owner_id = ?)""",
            (model_id, owner_id),
        ).fetchone()
    return cast(LibraryModel, dict(row)) if row else None


def download_model(
    path: Path, model_id: str, owner_id: str | None, *, owner_only: bool = False,
) -> tuple[LibraryModel, bytes] | None:
    with connect(path) as connection:
        row = connection.execute(
            """SELECT library_models.*, data FROM library_models
               JOIN library_model_files ON library_model_files.model_id = library_models.id
               WHERE id = ? AND (owner_id = ? OR (? AND published_at IS NOT NULL))""",
            (model_id, owner_id, not owner_only),
        ).fetchone()
    if row is None:
        return None
    record = dict(row)
    data: bytes = record.pop("data")
    return cast(LibraryModel, record), data


def set_published(path: Path, model_id: str, owner_id: str, published: bool) -> bool:
    with connect(path) as connection, connection:
        changed = connection.execute(
            """UPDATE library_models SET published_at = CASE WHEN ?
               THEN COALESCE(published_at, ?) ELSE NULL END WHERE id = ? AND owner_id = ?""",
            (published, now().isoformat(), model_id, owner_id),
        )
    return changed.rowcount == 1


def delete_model(path: Path, model_id: str, owner_id: str) -> bool:
    with connect(path) as connection, connection:
        changed = connection.execute(
            "DELETE FROM library_models WHERE id = ? AND owner_id = ?", (model_id, owner_id)
        )
    return changed.rowcount == 1
