import re
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from makersfridge_web.app import create_app
from makersfridge_web.config import Settings
from makersfridge_web.security import PASSWORDS, now, token, token_hash
from makersfridge_web.state import connect, migrate


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def settings(tmp_path: Path) -> Settings:
    return Settings(
        root=tmp_path,
        catalog_db=tmp_path / "catalog.sqlite",
        state_db=tmp_path / "state.sqlite",
        secret_key="test-secret",
        secure_cookies=False,
    )


def create_user(config: Settings, username: str = "admin", admin: bool = True) -> str:
    migrate(config.state_db)
    user_id = str(uuid4())
    with connect(config.state_db) as connection, connection:
        connection.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, 1, ?)",
            (
                user_id,
                username,
                PASSWORDS.hash("correct horse battery"),
                int(admin),
                now().isoformat(),
            ),
        )
    return user_id


async def submit_login(
    client: httpx.AsyncClient, username: str = "admin", password: str = "correct horse battery",
    **fields: str,
) -> httpx.Response:
    page = await client.get("/login")
    match = re.search(r'name="csrf" value="([^"]+)"', page.text)
    assert match is not None
    return await client.post(
        "/login",
        data={"username": username, "password": password, "csrf": match.group(1), **fields},
        follow_redirects=False,
    )


@pytest.mark.anyio
async def test_login_uses_hashed_session_and_csrf(tmp_path: Path) -> None:
    config = settings(tmp_path)
    create_user(config)
    transport = httpx.ASGITransport(app=create_app(config))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await submit_login(client)
        assert response.status_code == 303
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        raw_cookie = response.cookies["makersfridge_session"]
        with connect(config.state_db) as connection:
            session = connection.execute("SELECT * FROM sessions").fetchone()
        assert session is not None
        assert session["token_hash"] != raw_cookie
        assert len(session["csrf_token"]) > 20
        session_cookie = next(
            header for header in response.headers.get_list("set-cookie")
            if header.startswith("makersfridge_session=")
        )
        assert "max-age" not in session_cookie.casefold()


@pytest.mark.anyio
async def test_login_requires_a_token_from_the_current_browser(tmp_path: Path) -> None:
    config = settings(tmp_path)
    create_user(config)
    transport = httpx.ASGITransport(app=create_app(config))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        page = await client.get("/login")
        assert page.headers["cache-control"] == "private, no-store"
        assert "samesite=strict" in page.headers["set-cookie"].casefold()
        credentials = {"username": "admin", "password": "correct horse battery"}
        missing = await client.post("/login", data=credentials)
        wrong = await client.post("/login", data={**credentials, "csrf": token()})
        assert missing.status_code == wrong.status_code == 403
        with connect(config.state_db) as connection:
            assert connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        assert (await submit_login(client)).status_code == 303


@pytest.mark.anyio
async def test_login_failure_window_and_cooldown_expire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = settings(tmp_path)
    migrate(config.state_db)
    clock = now()
    monkeypatch.setattr("makersfridge_web.app.now", lambda: clock)
    transport = httpx.ASGITransport(app=create_app(config))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for _ in range(4):
            assert (await submit_login(client, username="missing")).status_code == 401
        clock += timedelta(minutes=15)
        for _ in range(5):
            assert (await submit_login(client, username="missing")).status_code == 401
        assert (await submit_login(client, username="missing")).status_code == 429
        clock += timedelta(minutes=15)
        assert (await submit_login(client, username="missing")).status_code == 401
        assert (await submit_login(client, username="missing")).status_code == 401
    with connect(config.state_db) as connection:
        attempt = connection.execute("SELECT * FROM login_attempts").fetchone()
        assert attempt["failures"] == 2
        assert attempt["window_started"] == clock.isoformat()
        assert attempt["blocked_until"] is None


@pytest.mark.anyio
async def test_legacy_session_authenticates_and_is_revoked_on_logout(tmp_path: Path) -> None:
    config = settings(tmp_path)
    create_user(config)
    transport = httpx.ASGITransport(app=create_app(config))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await submit_login(client)
        raw = login.cookies["makersfridge_session"]
        domain = next(iter(login.cookies.jar)).domain
        client.cookies.clear()
        client.cookies.set("makers_supply_session", raw, domain=domain)
        page = await client.get("/lists")
        assert page.status_code == 200
        assert "Maker's Fridge" in page.text
        with connect(config.state_db) as connection:
            csrf = connection.execute("SELECT csrf_token FROM sessions").fetchone()[0]
        response = await client.post("/logout", data={"csrf": csrf})
        assert response.status_code == 303
        assert "makers_supply_session" not in client.cookies
        with connect(config.state_db) as connection:
            assert connection.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
        client.cookies.set("makers_supply_session", raw, domain=domain)
        assert (await client.get("/lists")).status_code == 303


@pytest.mark.anyio
async def test_remember_me_persists_session_for_thirty_days(tmp_path: Path) -> None:
    config = settings(tmp_path)
    create_user(config)
    before = now()
    transport = httpx.ASGITransport(app=create_app(config))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await submit_login(client, remember_me="true")

    assert response.status_code == 303
    assert "max-age=2592000" in response.headers["set-cookie"].casefold()
    with connect(config.state_db) as connection:
        expiry = str(connection.execute("SELECT expires_at FROM sessions").fetchone()[0])
    lifetime = datetime.fromisoformat(expiry) - before
    assert 29 <= lifetime.days <= 30


@pytest.mark.anyio
async def test_invitation_is_single_use(tmp_path: Path) -> None:
    config = settings(tmp_path)
    admin_id = create_user(config)
    raw = token()
    with connect(config.state_db) as connection, connection:
        connection.execute(
            "INSERT INTO invites VALUES (?, ?, ?, NULL, NULL)",
            (token_hash(raw, config.secret_key), admin_id, "2999-01-01T00:00:00+00:00"),
        )
    transport = httpx.ASGITransport(app=create_app(config))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        page = await client.get(f"/invite/{raw}")
        assert page.status_code == 200
        first = await client.post(
            f"/invite/{raw}",
            data={"username": "maker", "password": "a secure password"},
            follow_redirects=False,
        )
        second = await client.post(
            f"/invite/{raw}",
            data={"username": "maker2", "password": "another secure password"},
        )
    assert first.status_code == 303
    assert second.status_code == 404
    for response in (page, first, second):
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
