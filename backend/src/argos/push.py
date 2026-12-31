"""Notifications: Web Push to the phone or browser (the Tailscale PWA) and macOS notices.

Web Push follows RFC 8030/8291/8292: the payload is encrypted for the browser
(aes128gcm, ECDH P-256 + HKDF) and the request signed with Argos's VAPID key (ES256 JWT).
The VAPID private key lives in the keychain (generated on first use); only its public key
leaves. Subscriptions may only point at known push services over https (an endpoint is a
URL the server POSTs to). A subscription the push service says is gone (404/410) is
deleted.

The notifier reads the event_log after its own cursor (like the automation engine) and
sends "approval needed" notices for new pending approvals, and once a day, at the time
set in Settings, the Today briefing (built from the database, no model call). Every
channel has a fake transport in tests: `PushSender.transport`, `MacNotifier.run`."""

import asyncio
import base64
import json
import logging
import os
import subprocess
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx2
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import services, today
from argos.config import Settings
from argos.connectors import get_state, put_state, seed_cursor
from argos.i18n import t
from argos.keychain import SecretStore
from argos.models import Approval, EventLog, PushSubscription, utcnow
from argos.ws import Hub

log = logging.getLogger(__name__)

VAPID_KEY = "webpush:vapid"  # keychain: the private key (PEM)
SETTING = "notifications"  # app_setting: {push, mac, approvals, briefing_time}
CURSOR = "notify:cursor"
BRIEFING_DAY = "notify:briefing_day"
DEFAULTS: dict[str, Any] = {"push": False, "mac": False, "approvals": True, "briefing_time": None}


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hkdf(salt: bytes, info: bytes, length: int, ikm: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def encrypt(payload: bytes, p256dh: str, auth: str, *, record_size: int = 4096) -> bytes:
    """RFC 8291 aes128gcm body for one subscription (a single record)."""
    ua_public = unb64url(p256dh)
    auth_secret = unb64url(auth)
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    sender = ec.generate_private_key(ec.SECP256R1())
    as_public = _point(sender.public_key())
    shared = sender.exchange(ec.ECDH(), ua_key)
    ikm = _hkdf(auth_secret, b"WebPush: info\x00" + ua_public + as_public, 32, shared)
    salt = os.urandom(16)
    cek = _hkdf(salt, b"Content-Encoding: aes128gcm\x00", 16, ikm)
    nonce = _hkdf(salt, b"Content-Encoding: nonce\x00", 12, ikm)
    if len(payload) + 17 > record_size:
        raise ValueError("payload too large for one record")
    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)  # \x02: last record
    header = salt + record_size.to_bytes(4, "big") + bytes([len(as_public)]) + as_public
    return header + ciphertext


def vapid_header(private: ec.EllipticCurvePrivateKey, endpoint: str, subject: str) -> str:
    """`Authorization: vapid t=<ES256 JWT>, k=<public key>` (RFC 8292)."""
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + 12 * 3600}
    claims["sub"] = subject  # pyright: ignore[reportArgumentType]
    header = b64url(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    body = b64url(json.dumps(claims, separators=(",", ":")).encode())
    signing = f"{header}.{body}".encode()
    r, s = decode_dss_signature(private.sign(signing, ec.ECDSA(hashes.SHA256())))
    signature = b64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    public = b64url(_point(private.public_key()))
    return f"vapid t={header}.{body}.{signature}, k={public}"


def endpoint_allowed(endpoint: str, hosts: list[str]) -> bool:
    try:
        parts = urlsplit(endpoint)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return False
    return any(host == h or host.endswith("." + h) for h in hosts)


class PushSender:
    def __init__(self, secrets: SecretStore, settings: Settings) -> None:
        self.secrets = secrets
        self.settings = settings
        # Tests swap this for httpx2.MockTransport.
        self.transport: httpx2.AsyncBaseTransport | None = None
        self._key: ec.EllipticCurvePrivateKey | None = None
        self._lock = asyncio.Lock()

    async def private_key(self) -> ec.EllipticCurvePrivateKey:
        async with self._lock:
            if self._key is None:
                pem = await self.secrets.get(VAPID_KEY)
                if pem is None:
                    key = ec.generate_private_key(ec.SECP256R1())
                    pem = key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    ).decode()
                    await self.secrets.set(VAPID_KEY, pem)
                loaded = serialization.load_pem_private_key(pem.encode(), None)
                assert isinstance(loaded, ec.EllipticCurvePrivateKey)
                self._key = loaded
            return self._key

    async def public_key(self) -> str:
        return b64url(_point((await self.private_key()).public_key()))

    async def send(self, session: AsyncSession, message: dict[str, Any]) -> tuple[int, int]:
        """To every subscription: (delivered, failed). Gone ones are deleted."""
        key = await self.private_key()
        payload = json.dumps(message, ensure_ascii=False).encode()[:3000]
        subs = list(await session.scalars(select(PushSubscription)))
        sent = failed = 0
        gone: list[PushSubscription] = []
        async with httpx2.AsyncClient(
            timeout=15, follow_redirects=False, transport=self.transport
        ) as http:
            for sub in subs:
                if not endpoint_allowed(sub.endpoint, self.settings.push_hosts):
                    failed += 1
                    continue
                try:
                    body = encrypt(payload, sub.p256dh, sub.auth)
                    response = await http.post(
                        sub.endpoint,
                        content=body,
                        headers={
                            "Authorization": vapid_header(
                                key, sub.endpoint, self.settings.vapid_subject
                            ),
                            "Content-Encoding": "aes128gcm",
                            "Content-Type": "application/octet-stream",
                            "TTL": "86400",
                            "Urgency": "normal",
                        },
                    )
                except (httpx2.HTTPError, ValueError) as exc:
                    log.warning("web push failed: %s", type(exc).__name__)
                    failed += 1
                    continue
                if response.status_code in {404, 410}:
                    gone.append(sub)
                    failed += 1
                elif response.status_code >= 400:
                    log.warning("web push refused: %s", response.status_code)
                    failed += 1
                else:
                    sent += 1
        if gone:
            async with services.write_lock(session):
                for sub in gone:
                    await session.delete(sub)
        return sent, failed


class MacNotifier:
    """macOS Notification Center through osascript (title and text passed as arguments,
    never spliced into the script). Tests swap `run`."""

    SCRIPT = [
        "-e",
        "on run argv",
        "-e",
        "display notification (item 2 of argv) with title (item 1 of argv)",
        "-e",
        "end run",
    ]

    def __init__(self) -> None:
        self.run: Callable[[list[str]], None] = self._osascript

    @staticmethod
    def _osascript(args: list[str]) -> None:
        subprocess.run(["osascript", *args], check=False, timeout=10, capture_output=True)

    def available(self) -> bool:
        return os.uname().sysname == "Darwin"

    async def notify(self, title: str, body: str) -> bool:
        if not self.available():
            return False
        await asyncio.to_thread(self.run, [*self.SCRIPT, title[:200], body[:500]])
        return True


class Notifier:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        hub: Hub,
        settings: Settings,
        push: PushSender,
        mac: MacNotifier,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.hub = hub
        self.settings = settings
        self.push = push
        self.mac = mac
        self.tz = ZoneInfo(settings.timezone)
        self._lock = asyncio.Lock()

    async def config(self, session: AsyncSession) -> dict[str, Any]:
        return {**DEFAULTS, **(await services.get_setting(session, SETTING) or {})}

    async def send(self, title: str, body: str, url: str = "/") -> dict[str, int | bool]:
        """Through every channel that is on: {"push": delivered, "failed": n, "mac": bool}."""
        async with self.sessionmaker() as session:
            config = await self.config(session)
            sent = failed = 0
            if config["push"]:
                sent, failed = await self.push.send(
                    session, {"title": title, "body": body, "url": url}
                )
        mac = bool(config["mac"]) and await self.mac.notify(title, body)
        return {"push": sent, "failed": failed, "mac": mac}

    async def seed(self) -> None:
        """Seeds the event cursor before the app serves requests (see seed_cursor)."""
        async with self.sessionmaker() as session:
            await seed_cursor(session, CURSOR)

    async def loop(self) -> None:
        while True:
            try:
                await self.tick(utcnow())
            except Exception:
                log.exception("notifier pass failed")
            await asyncio.sleep(self.settings.notify_tick)

    async def tick(self, now: datetime) -> None:
        async with self._lock:
            await self._approvals()
            await self._briefing(now)

    async def _approvals(self) -> None:
        async with self.sessionmaker() as session:
            if await seed_cursor(session, CURSOR):  # normally done by seed() at startup
                return
            cursor = await get_state(session, CURSOR)
            entries = list(
                await session.scalars(
                    select(EventLog)
                    .where(
                        EventLog.seq > cursor,
                        EventLog.object_type == "approval",
                        EventLog.kind == "object.created",
                    )
                    .order_by(EventLog.seq)
                    .limit(50)
                )
            )
            newest = await session.scalar(select(func.max(EventLog.seq))) or cursor
            await put_state(session, CURSOR, newest)
            config = await self.config(session)
            pending = [
                a
                for e in entries
                if (a := await session.get(Approval, e.object_id)) is not None
                and a.status == "pending"
            ]
        if not config["approvals"] or not pending:
            return
        n = len(pending)
        await self.send(
            t("승인이 필요해요", "Approval needed"),
            t(
                f"승인을 기다리는 요청이 {n}개 있어요.",
                f"{'1 request is' if n == 1 else f'{n} requests are'} waiting for your approval.",
            ),
            "/approvals",
        )

    async def _briefing(self, now: datetime) -> None:
        local = now.astimezone(self.tz)
        async with self.sessionmaker() as session:
            config = await self.config(session)
            at = config.get("briefing_time")
            if not at:
                return
            hour, minute = (int(x) for x in str(at).split(":"))
            if (local.hour, local.minute) < (hour, minute) or local.hour >= 12 and hour < 12:
                return  # not yet, or a morning briefing missed until noon: skipped today
            day = local.date().isoformat()
            if await get_state(session, BRIEFING_DAY) == day:
                return
            await put_state(session, BRIEFING_DAY, day)
            brief = await today.briefing(session, self.settings.timezone, now)
        await self.send(t("오늘 브리핑", "Today's briefing"), briefing_text(brief), "/today")


def briefing_text(brief: Any) -> str:
    """Counts only: a notice passes through the browser's push service (encrypted, but
    titles of private spaces have no reason to leave the Mac)."""
    events, due, waiting = len(brief.events), len(brief.due_tasks), len(brief.approvals)
    parts = [
        t(f"일정 {events}개", f"{events} {'event' if events == 1 else 'events'}"),
        t(f"마감 할 일 {due}개", f"{due} {'task' if due == 1 else 'tasks'} due"),
    ]
    if waiting:
        approvals = "approval" if waiting == 1 else "approvals"
        parts.append(t(f"승인 대기 {waiting}개", f"{waiting} {approvals} waiting"))
    counts = " · ".join(parts)
    return t(f"오늘 {counts}이에요.", f"Today: {counts}")
