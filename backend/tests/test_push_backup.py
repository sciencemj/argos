"""Web Push (RFC 8291 encryption checked with an independent decoder, VAPID signature
checked with the public key), the notifier (approvals, the daily briefing, macOS
fallback), daily database backups and the desktop server's frontend. No real push
service, no osascript, no network."""

import asyncio
import base64
import json
import os
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import http_ece  # pyright: ignore[reportMissingTypeStubs]
import httpx2
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from fastapi.testclient import TestClient

from argos import backup, desktop, i18n
from argos.config import Settings
from argos.main import create_app
from argos.models import Approval
from argos.push import (
    Notifier,
    b64url,
    briefing_text,
    encrypt,
    endpoint_allowed,
    unb64url,
    vapid_header,
)

API = "/api/v1"
FCM = "https://fcm.googleapis.com/fcm/send/abc"


def browser_keys() -> tuple[ec.EllipticCurvePrivateKey, str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return key, b64url(public), b64url(os.urandom(16))


def test_payload_decrypts_with_the_browser_keys() -> None:
    key, p256dh, auth = browser_keys()
    body = encrypt(b'{"title":"hi"}', p256dh, auth)
    plain = http_ece.decrypt(  # pyright: ignore[reportUnknownMemberType]
        body, private_key=key, auth_secret=unb64url(auth), version="aes128gcm"
    )
    assert plain == b'{"title":"hi"}'


def test_vapid_header_is_a_valid_es256_token() -> None:
    private = ec.generate_private_key(ec.SECP256R1())
    header = vapid_header(private, FCM, "mailto:a@example.com")
    token, key = header.removeprefix("vapid t=").split(", k=")
    head, claims, signature = token.split(".")
    payload = json.loads(base64.urlsafe_b64decode(claims + "=="))
    assert (
        payload["aud"] == "https://fcm.googleapis.com" and payload["sub"] == "mailto:a@example.com"
    )
    raw = unb64url(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:]))
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64url(key))
    public.verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


def test_only_known_push_services_over_https() -> None:
    hosts = Settings(_env_file=None).push_hosts  # pyright: ignore[reportCallIssue]
    assert endpoint_allowed(FCM, hosts)
    assert endpoint_allowed("https://web.push.apple.com/QG", hosts)
    assert not endpoint_allowed("http://fcm.googleapis.com/x", hosts)
    assert not endpoint_allowed("https://127.0.0.1/x", hosts)
    assert not endpoint_allowed("https://evilfcm.googleapis.com.example/x", hosts)


class PushService:
    def __init__(self) -> None:
        self.seen: list[httpx2.Request] = []
        self.status = 201

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.seen.append(request)
        return httpx2.Response(self.status)


@pytest.fixture
def app(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Any, TestClient, PushService, list[list[str]]]]:
    # Tests tick by hand: the pass at startup reads the real clock, and in the morning it could
    # announce a real briefing in the middle of a test.
    async def idle(_: Notifier) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(Notifier, "loop", idle)
    application = create_app(settings)
    with TestClient(application) as client:
        service = PushService()
        application.state.notifier.push.transport = httpx2.MockTransport(service)
        mac: list[list[str]] = []
        application.state.notifier.mac.run = mac.append
        application.state.notifier.mac.available = lambda: True
        yield application, client, service, mac


def subscribe(client: TestClient, endpoint: str = FCM) -> tuple[ec.EllipticCurvePrivateKey, str]:
    key, p256dh, auth = browser_keys()
    body = {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}, "label": "폰"}
    response = client.post(f"{API}/notifications/subscriptions", json=body)
    assert response.status_code == 201, response.text
    return key, auth


def test_test_notification_reaches_every_channel_that_is_on(
    app: tuple[Any, TestClient, PushService, list[list[str]]],
) -> None:
    application, client, service, mac = app
    info = client.get(f"{API}/notifications").json()
    assert len(unb64url(info["vapid_public_key"])) == 65
    assert application.state.secrets.values["webpush:vapid"].startswith("-----BEGIN PRIVATE KEY")
    key, auth = subscribe(client)
    off = client.post(f"{API}/notifications/test").json()
    assert off == {"push": 0, "failed": 0, "mac": False} and service.seen == []

    client.put(f"{API}/notifications", json={"push": True, "mac": True, "approvals": True})
    sent = client.post(f"{API}/notifications/test").json()
    assert sent == {"push": 1, "failed": 0, "mac": True}
    request = service.seen[0]
    assert request.headers["Content-Encoding"] == "aes128gcm"
    assert request.headers["Authorization"].endswith(info["vapid_public_key"])
    plain = http_ece.decrypt(  # pyright: ignore[reportUnknownMemberType]
        request.content, private_key=key, auth_secret=unb64url(auth), version="aes128gcm"
    )
    assert json.loads(plain)["title"] == "Argos 알림 시험"
    assert mac[0][-2:] == ["Argos 알림 시험", "이 알림이 보이면 잘 연결된 거예요."]
    # The subscription keys never reach the audit log.
    assert auth not in json.dumps(client.get(f"{API}/events-log").json())


def test_a_gone_subscription_is_dropped(
    app: tuple[Any, TestClient, PushService, list[list[str]]],
) -> None:
    _, client, service, _ = app
    subscribe(client)
    client.put(f"{API}/notifications", json={"push": True})
    service.status = 410
    assert client.post(f"{API}/notifications/test").json()["failed"] == 1
    assert client.get(f"{API}/notifications").json()["subscriptions"] == 0


def test_unknown_push_endpoints_are_refused(
    app: tuple[Any, TestClient, PushService, list[list[str]]],
) -> None:
    _, client, _, _ = app
    _key, p256dh, auth = browser_keys()
    body = {"endpoint": "https://127.0.0.1:8000/hook", "keys": {"p256dh": p256dh, "auth": auth}}
    response = client.post(f"{API}/notifications/subscriptions", json=body)
    assert response.status_code == 403 and response.json()["code"] == "push_endpoint"


@pytest.mark.unknown_sources
def test_new_approvals_and_the_briefing_are_announced_once(
    app: tuple[Any, TestClient, PushService, list[list[str]]],
) -> None:
    application, client, service, mac = app
    subscribe(client)
    client.put(
        f"{API}/notifications",
        json={"push": True, "mac": False, "approvals": True, "briefing_time": "08:00"},
    )
    notifier = application.state.notifier
    seven = datetime(2026, 12, 7, 7, 0, tzinfo=UTC) - timedelta(hours=9)  # 07:00 Seoul
    client.portal.call(notifier.tick, seven)  # pyright: ignore[reportOptionalMemberAccess]

    async def ask() -> None:
        from argos import services

        async with application.state.sessionmaker() as session:
            await services.create(
                session, application.state.hub, Approval, {"action": "tool"}, "agent:argos"
            )

    client.portal.call(ask)  # pyright: ignore[reportOptionalMemberAccess]
    client.portal.call(notifier.tick, seven)  # pyright: ignore[reportOptionalMemberAccess]
    client.portal.call(notifier.tick, seven)  # pyright: ignore[reportOptionalMemberAccess]
    assert len(service.seen) == 1  # one approval notice; no briefing before 08:00
    eight = seven + timedelta(hours=1, minutes=5)
    client.portal.call(notifier.tick, eight)  # pyright: ignore[reportOptionalMemberAccess]
    client.portal.call(notifier.tick, eight + timedelta(minutes=1))  # pyright: ignore[reportOptionalMemberAccess]
    assert len(service.seen) == 2 and mac == []


def test_the_briefing_counts_in_english() -> None:
    i18n.set_language("en")

    def text(events: int, due: int, approvals: int) -> str:
        lists = {"events": [0] * events, "due_tasks": [0] * due, "approvals": [0] * approvals}
        return briefing_text(SimpleNamespace(**lists))

    assert text(1, 0, 0) == "Today: 1 event · 0 tasks due"
    assert text(2, 1, 1) == "Today: 2 events · 1 task due · 1 approval waiting"


# Backups ---------------------------------------------------------------------------------


def test_backups_are_consistent_private_and_pruned(tmp_path: Path) -> None:
    db = tmp_path / "live.db"
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE t (x)")
        connection.execute("INSERT INTO t VALUES ('살아 있음')")
    folder = tmp_path / "backups"
    before = os.umask(0o022)
    try:
        start = datetime(2026, 12, 6, tzinfo=UTC)
        for day in range(4):
            backup.backup_db(db, folder, 3, start + timedelta(days=day))
    finally:
        os.umask(before)
    found = backup.list_backups(folder)
    assert [b.name for b in found] == [
        "argos-os-20261207-000000.db",
        "argos-os-20261208-000000.db",
        "argos-os-20261209-000000.db",
    ]
    assert folder.stat().st_mode & 0o777 == 0o700
    copy = folder / found[-1].name
    assert copy.stat().st_mode & 0o777 == 0o600
    with sqlite3.connect(copy) as connection:
        assert connection.execute("SELECT x FROM t").fetchall() == [("살아 있음",)]


def test_a_backup_is_named_only_when_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "live.db"
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE t (x)")
    folder = tmp_path / "backups"
    folder.mkdir(mode=0o700)
    (folder / ".tmp-argos-crashed.db").write_bytes(b"half")  # left by a crash
    seen: list[list[str]] = []
    fail = [False]
    real = sqlite3.connect

    class Source:
        """The live database: looks at the folder while the copy is being written."""

        def __init__(self, inner: sqlite3.Connection) -> None:
            self.inner = inner

        def backup(self, target: sqlite3.Connection) -> None:
            seen.append(sorted(os.listdir(folder)))
            self.inner.backup(target)
            if fail[0]:
                raise sqlite3.OperationalError("disk I/O error")

        def close(self) -> None:
            self.inner.close()

    def connect(path: Any, *args: Any, **kwargs: Any) -> Any:
        inner = real(path, *args, **kwargs)
        return Source(inner) if Path(path) == db else inner

    monkeypatch.setattr(backup.sqlite3, "connect", connect)
    start = datetime(2026, 12, 6, tzinfo=UTC)
    made = backup.backup_db(db, folder, 3, start)
    (during,) = seen
    assert made.name not in during  # not under its final name while being written
    assert [n for n in during if n.startswith(".tmp-argos-")] != [".tmp-argos-crashed.db"]
    assert all(not n.startswith("argos-os-") for n in during)
    assert sorted(os.listdir(folder)) == [made.name]  # the stale copy is gone too
    assert [b.name for b in backup.list_backups(folder)] == [made.name]

    fail[0] = True
    with pytest.raises(sqlite3.OperationalError):
        backup.backup_db(db, folder, 3, start + timedelta(days=1))
    assert sorted(os.listdir(folder)) == [made.name]  # no half copy, under any name


def test_retention_never_follows_a_folder_swapped_for_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "live.db"
    sqlite3.connect(db).close()
    folder = tmp_path / "backups"
    folder.mkdir(mode=0o700)
    outside = tmp_path / "outside"
    outside.mkdir()
    victims = ["argos-os-20000101-000000.db", "argos-os-20000102-000000.db"]
    for name in victims:
        (outside / name).write_bytes(b"someone else's")
    real = sqlite3.connect

    class Source:
        """While the copy is written, the folder is moved and a link put in its place."""

        def __init__(self, inner: sqlite3.Connection) -> None:
            self.inner = inner

        def backup(self, target: sqlite3.Connection) -> None:
            self.inner.backup(target)
            folder.rename(tmp_path / "moved")
            folder.symlink_to(outside, target_is_directory=True)

        def close(self) -> None:
            self.inner.close()

    def connect(path: Any, *args: Any, **kwargs: Any) -> Any:
        inner = real(path, *args, **kwargs)
        return Source(inner) if Path(path) == db else inner

    monkeypatch.setattr(backup.sqlite3, "connect", connect)
    made = backup.backup_db(db, folder, 1, datetime(2026, 12, 6, tzinfo=UTC))
    assert sorted(os.listdir(outside)) == victims  # nothing deleted through the link
    assert os.listdir(tmp_path / "moved") == [made.name]  # the copy is where it began
    assert backup.list_backups(folder) == []  # a linked folder lists nothing


def test_sqlite_never_opens_a_path_in_the_backup_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "live.db"
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE t (x)")
        connection.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(5000)])
    folder = tmp_path / "backups"
    opened: list[str] = []
    real = sqlite3.connect

    def connect(path: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        opened.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(backup.sqlite3, "connect", connect)
    made = backup.backup_db(db, folder, 3, datetime(2026, 12, 6, tzinfo=UTC))
    # Only the live database and memory: the copy is written through the descriptor.
    assert opened == [str(db), ":memory:"]
    monkeypatch.undo()
    with sqlite3.connect(folder / made.name) as copy:
        assert copy.execute("SELECT count(*) FROM t").fetchone() == (5000,)
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert (folder / made.name).stat().st_mode & 0o777 == 0o600


def test_a_linked_backup_folder_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "live.db"
    sqlite3.connect(db).close()
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "backups").symlink_to(outside, target_is_directory=True)
    with pytest.raises(Exception, match="not a plain folder"):
        backup.backup_db(db, tmp_path / "backups", 3, datetime.now(UTC))
    assert list(outside.iterdir()) == []


def test_backup_now_and_the_list_in_settings(client: TestClient) -> None:
    assert client.get(f"{API}/backups").json()["backups"] == []
    made = client.post(f"{API}/backups")
    assert made.status_code == 201
    listed = made.json()
    assert listed["keep"] == 14 and len(listed["backups"]) == 1
    assert client.put(f"{API}/backups/config", json={"keep": 2}).json()["keep"] == 2
    assert client.put(f"{API}/backups/config", json={"keep": 0}).status_code == 422


# The desktop server ----------------------------------------------------------------------


def test_the_built_frontend_is_served_beside_the_api(settings: Settings, tmp_path: Path) -> None:
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<html>argos</html>")
    (web / "assets" / "app-1.js").write_text("js")
    settings.static_dir = web
    with TestClient(create_app(settings)) as client:
        assert client.get("/settings").text == "<html>argos</html>"
        asset = client.get("/assets/app-1.js")
        assert asset.text == "js" and "immutable" in asset.headers["Cache-Control"]
        assert client.get("/api/v1/nope").status_code == 404
        assert client.get("/api/v1/health").json()["status"] == "ok"
        assert client.get("/../config.py").text == "<html>argos</html>"


def test_a_failed_start_is_told_in_the_apps_language(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def told() -> str:
        desktop.read_language(tmp_path)
        with pytest.raises(SystemExit), desktop.startup_errors():
            raise RuntimeError("bad")
        return capsys.readouterr().err.splitlines()[-1]

    assert told().startswith("ARGOS_STARTUP_ERROR: 서버를 시작하지 못했어요.")  # no file yet
    (tmp_path / "language").write_text("en")
    assert told().startswith("ARGOS_STARTUP_ERROR: Couldn't start the server.")


def test_desktop_path_keeps_the_login_shells_tools_first() -> None:
    merged = desktop.merged_path("/opt/tools:/usr/bin", "/usr/bin:/bin")
    assert merged.split(":")[:3] == ["/opt/tools", "/usr/bin", "/bin"]
    assert "/opt/homebrew/bin" in merged.split(":")
