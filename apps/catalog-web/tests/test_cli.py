import logging
from pathlib import Path
from uuid import uuid4

import pytest
from makersfridge_web.cli import InvitationAccessLogFilter, app
from makersfridge_web.security import PASSWORDS, now
from makersfridge_web.state import connect, migrate
from typer.testing import CliRunner


def test_create_admin_if_missing_is_non_interactive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_db = tmp_path / "state.sqlite"
    migrate(state_db)
    with connect(state_db) as connection, connection:
        connection.execute(
            "INSERT INTO users VALUES (?, 'admin', ?, 1, 1, ?)",
            (str(uuid4()), PASSWORDS.hash("correct horse battery"), now().isoformat()),
        )
    monkeypatch.setenv("MAKERSFRIDGE_ROOT", str(tmp_path))
    monkeypatch.setenv("MAKERSFRIDGE_CATALOG_DB", str(tmp_path / "catalog.sqlite"))
    monkeypatch.setenv("MAKERSFRIDGE_STATE_DB", str(state_db))
    monkeypatch.setenv("MAKERSFRIDGE_SECRET_KEY", "test-secret")

    result = CliRunner().invoke(app, ["create-admin", "admin", "--if-missing"])

    assert result.exit_code == 0
    assert "already exists" in result.stdout


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/invite/test-token?source=mail", "/invite/[redacted]"),
        ("/proxy/invite%2Ftest-token", "/invite/[redacted]"),
        ("/lists", "/lists"),
    ],
)
def test_access_log_filter_redacts_invitation_requests(path: str, expected: str) -> None:
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("test", "GET", path, "1.1", 200), None,
    )
    assert InvitationAccessLogFilter().filter(record)
    assert record.getMessage() == f'test - "GET {expected} HTTP/1.1" 200'
