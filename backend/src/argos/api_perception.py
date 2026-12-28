"""OS perception API: settings, on-demand capture, clearing, and the macOS Shortcuts
webhook (Bearer token in the keychain)."""

import hmac
import ipaddress
import secrets as pysecrets
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select

from argos import full_auto, perception, services, today
from argos.api import USER, HubDep, Session
from argos.api_agents import RunnerDep, Secrets, begin_turn
from argos.models import Memory, Space, Task
from argos.perception import OsPerceptionReader, PerceptionConfig
from argos.schemas import (
    MessageIn,
    PerceptionItem,
    ShortcutIn,
    ShortcutOut,
    ShortcutToken,
)
from argos.tools import memory_scope
from argos.ws import origin_allowed

ACTOR = "shortcut"
_TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def _client_ip(request: Request) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return None


def _require_local(request: Request) -> None:
    """Every perception route (settings, capture, clearing, the token, the webhook) answers
    only this Mac or my tailnet, and never a page on another site."""
    ip = _client_ip(request)
    if ip is None or not (ip.is_loopback or any(ip in net for net in _TAILNET)):
        raise services.ForbiddenError("OS perception answers this Mac only", "not_local")
    allowed = request.app.state.settings.ws_allowed_origins
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none") or (
        not origin_allowed(request.headers.get("origin"), allowed)
    ):
        raise services.ForbiddenError("cross-site request refused", "cross_site")


# Set by `tailscale serve` (or any proxy) in front of Argos: the request is not this Mac's.
_PROXIED = ("tailscale-user-login", "tailscale-user-name", "x-forwarded-for", "forwarded")


def _remote(request: Request) -> bool:
    ip = _client_ip(request)
    return any(h in request.headers for h in _PROXIED) or not (ip and ip.is_loopback)


def _manage(request: Request) -> None:
    """Settings and clearing: this Mac, or a tailnet user named in
    ARGOS_PERCEPTION_REMOTE_USERS (the login tailscale serve vouches for)."""
    if not _remote(request):
        return
    login = request.headers.get("tailscale-user-login", "")
    if not login or login not in request.app.state.settings.perception_remote_users:
        raise services.ForbiddenError("this tailnet user may not manage it", "remote_user")


def _this_mac(request: Request) -> None:
    """Reading the clipboard and rotating the token: on this Mac only, never via a proxy."""
    if _remote(request):
        raise services.ForbiddenError("only on this Mac", "this_mac_only")


Manage = Depends(_manage)
ThisMac = Depends(_this_mac)


router = APIRouter(prefix="/api/v1", dependencies=[Depends(_require_local)])


def _reader(request: Request) -> OsPerceptionReader:
    return request.app.state.perception_reader


Reader = Annotated[OsPerceptionReader, Depends(_reader)]


class PerceptionOut(PerceptionConfig):
    has_token: bool
    recent: list[PerceptionItem]


async def _out(session: Session, secrets: Secrets) -> PerceptionOut:
    config = await perception.load_config(session)
    return PerceptionOut(
        **config.model_dump(),
        has_token=bool(await secrets.get(perception.TOKEN_KEY)),
        recent=[PerceptionItem.model_validate(i) for i in await perception.recent(session)],
    )


@router.get("/perception", dependencies=[Manage])
async def get_perception(session: Session, secrets: Secrets) -> PerceptionOut:
    return await _out(session, secrets)


@router.put("/perception", dependencies=[Manage])
async def put_perception(
    body: PerceptionConfig, session: Session, hub: HubDep, secrets: Secrets
) -> PerceptionOut:
    await perception.save_config(session, hub, body, USER)
    return await _out(session, secrets)


@router.post("/perception/capture", dependencies=[ThisMac])
async def capture(session: Session, reader: Reader) -> PerceptionItem:
    return PerceptionItem.model_validate(await perception.capture(session, reader))


@router.delete("/perception/recent", status_code=204, dependencies=[Manage])
async def clear_recent(session: Session, hub: HubDep, runner: RunnerDep) -> Response:
    for run_id in await perception.clear_recent(session, hub):
        runner.cancel(run_id)  # it read what was just cleared
    return Response(status_code=204)


@router.post("/perception/shortcut/token", dependencies=[ThisMac])
async def rotate_token(secrets: Secrets) -> ShortcutToken:
    """A new token replaces the old one. This response is the only time it is shown."""
    token = pysecrets.token_urlsafe(32)
    await secrets.set(perception.TOKEN_KEY, token)
    return ShortcutToken(token=token)


async def _authorize(request: Request, secrets: Secrets) -> None:
    expected = await secrets.get(perception.TOKEN_KEY)
    scheme, _, given = request.headers.get("authorization", "").partition(" ")
    if not (
        expected
        and scheme.lower() == "bearer"
        and hmac.compare_digest(given.strip().encode(), expected.encode())
    ):
        raise services.UnauthorizedError("missing or wrong shortcut token", "bad_token")


@router.post("/perception/shortcut")
async def shortcut(
    body: ShortcutIn,
    request: Request,
    session: Session,
    hub: HubDep,
    runner: RunnerDep,
    secrets: Secrets,
) -> ShortcutOut:
    """From a macOS Shortcut: the text (redacted like any capture) becomes a task, a note,
    or a new conversation in #today or the given space."""
    await _authorize(request, secrets)
    if not (await perception.load_config(session)).shortcuts_enabled:
        raise services.ForbiddenError("macOS Shortcuts are off", "shortcut_off")
    text, _ = perception.redact(body.text.strip())
    if body.url:
        text = f"{text}\n\n{perception.redact_url(body.url)[0]}"
    if body.space_id is not None and await session.get(Space, body.space_id) is None:
        raise services.NotFoundError(f"space {body.space_id} not found")
    if body.action == "ask":
        space_id = body.space_id or await today.today_space_id(session)
        if space_id is None:
            raise services.NotFoundError("the #today space is gone", "no_today")
        posted = await begin_turn(
            request.app.state,
            session,
            hub,
            runner,
            space_id,
            MessageIn(body=text, new_thread=True),
            actor=ACTOR,
            force_mode=full_auto.NEXT,  # it may run by itself: it asks before it deletes
        )
        return ShortcutOut(action="ask", id=posted.message.id, space_id=space_id)
    if body.action == "note":
        data = {"scope": memory_scope(body.space_id), "content": text}
        memory = await services.create(session, hub, Memory, data, ACTOR)
        return ShortcutOut(action="note", id=memory.id, space_id=body.space_id)
    space_id = body.space_id or await session.scalar(
        select(Space.id).order_by(Space.kind != "personal", Space.position).limit(1)
    )
    if space_id is None:
        raise services.NotFoundError("no space yet")
    title, _, rest = text.partition("\n")
    data = {"space_id": space_id, "title": title[:500], "notes": rest.strip() or None}
    task = await services.create(session, hub, Task, data, ACTOR)
    return ShortcutOut(action="task", id=task.id, space_id=space_id)
