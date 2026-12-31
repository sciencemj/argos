"""Integrations API: external connectors, automation rules, notifications (Web Push,
macOS) and database backups."""

from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import delete, func, select

from argos import automation, caldav_sync, services
from argos.api import USER, HubDep, Session
from argos.automation import Automations
from argos.backup import SETTING as BACKUP_SETTING
from argos.backup import Backups
from argos.connectors import ConnectorError, Connectors, secret_key
from argos.i18n import t
from argos.models import AutomationRule, AutomationRun, Bot, PushSubscription, Space, utcnow
from argos.push import SETTING as NOTIFY_SETTING
from argos.push import Notifier, endpoint_allowed
from argos.schemas import (
    AutomationIn,
    AutomationOut,
    AutomationPatch,
    AutomationRunOut,
    BackupConfig,
    BackupOut,
    BackupsOut,
    CalendarConflictOut,
    ConflictResolve,
    ConflictsResolved,
    ConnectorOut,
    ConnectorPatch,
    ConnectorStatus,
    NotificationConfig,
    NotificationsOut,
    NotifyTestOut,
    PushSubscriptionDelete,
    PushSubscriptionIn,
)

router = APIRouter(prefix="/api/v1")


def _connectors(request: Request) -> Connectors:
    return request.app.state.connectors


def _automations(request: Request) -> Automations:
    return request.app.state.automations


def _notifier(request: Request) -> Notifier:
    return request.app.state.notifier


def _backups(request: Request) -> Backups:
    return request.app.state.backups


ConnectorsDep = Annotated[Connectors, Depends(_connectors)]
AutomationsDep = Annotated[Automations, Depends(_automations)]
NotifierDep = Annotated[Notifier, Depends(_notifier)]
BackupsDep = Annotated[Backups, Depends(_backups)]


# Connectors ------------------------------------------------------------------------------


async def _connector_out(session: Session, connectors: Connectors, key: str) -> ConnectorOut:
    module = connectors.module(key)
    config = await connectors.config(session, key)
    settings = {k: v for k, v in config.items() if k not in {"enabled", "interval_minutes"}}
    status = await connectors.status(session, key)
    return ConnectorOut(
        key=key,  # pyright: ignore[reportArgumentType]
        label=module.label,
        enabled=bool(config.get("enabled")),
        interval_minutes=int(config.get("interval_minutes") or module.default_interval),
        settings=settings,
        has_secret=bool(await connectors.secrets.get(secret_key(key))),
        running=connectors.running(key),
        status=ConnectorStatus.model_validate(status),
    )


@router.get("/connectors")
async def list_connectors(session: Session, connectors: ConnectorsDep) -> list[ConnectorOut]:
    return [await _connector_out(session, connectors, key) for key in connectors.modules]


@router.patch("/connectors/{key}")
async def update_connector(
    key: str, body: ConnectorPatch, session: Session, connectors: ConnectorsDep
) -> ConnectorOut:
    async with connectors.lock:
        await connectors.save(
            session,
            key,
            enabled=body.enabled,
            interval_minutes=body.interval_minutes,
            settings=body.settings,
            secret=body.secret,
            actor_name=USER,
        )
    out = await _connector_out(session, connectors, key)
    # Switched on (or given a new secret while on): a first sync right away.
    if out.enabled and (body.enabled or body.secret) and not connectors.running(key):
        connectors.sync_now(key)
        out.running = True
    return out


@router.post("/connectors/{key}/sync", status_code=202)
async def sync_connector(key: str, session: Session, connectors: ConnectorsDep) -> ConnectorOut:
    config = await connectors.config(session, key)
    if not config.get("enabled"):
        raise services.InvalidError("switch the connector on first", "connector_off")
    connectors.sync_now(key)
    return await _connector_out(session, connectors, key)


@router.get("/connectors/caldav/conflicts")
async def calendar_conflicts(session: Session) -> list[CalendarConflictOut]:
    return [CalendarConflictOut(**c) for c in await caldav_sync.conflicts(session)]


@router.post("/connectors/caldav/conflicts")
async def resolve_conflicts(
    body: ConflictResolve, session: Session, hub: HubDep, connectors: ConnectorsDep
) -> ConflictsResolved:
    module = connectors.module(caldav_sync.KEY)
    assert isinstance(module, caldav_sync.CalDAVConnector)
    config = await connectors.config(session, caldav_sync.KEY)
    password = await connectors.secrets.get(secret_key(caldav_sync.KEY))
    if not password or not config.get("username"):
        raise services.InvalidError("connect the calendar first", "connector_secret")
    url = config.get("server_url") or connectors.settings.caldav_url
    server = module.server_factory(url, config["username"], password)
    try:
        done, kept = await caldav_sync.resolve(
            session,
            hub,
            server,
            {row.id: row.version for row in body.rows},
            body.keep,
            calendar_name=config.get("calendar_name") or "Argos",
            now=utcnow(),
            tz=ZoneInfo(connectors.settings.timezone),
        )
    except ConnectorError as exc:
        raise services.InvalidError(str(exc), "calendar_unreachable") from None
    finally:
        await server.aclose()
    return ConflictsResolved(done=done, kept=kept)


# Automations -----------------------------------------------------------------------------


async def _check_refs(session: Session, space_id: str | None, bot_id: str | None) -> None:
    if space_id is not None and await session.get(Space, space_id) is None:
        raise services.NotFoundError("space not found")
    if bot_id and await session.get(Bot, bot_id) is None:
        raise services.NotFoundError("bot not found")


def _automation_out(
    rule: AutomationRule, last: AutomationRun | None, automations: Automations
) -> AutomationOut:
    out = AutomationOut.model_validate(rule)
    out.last_run = AutomationRunOut.model_validate(last) if last else None
    if rule.enabled and rule.trigger_kind == "cron" and rule.cron_expr:
        try:
            out.next_run_at = automation.next_run(rule.cron_expr, utcnow(), automations.tz)
        except services.InvalidError:
            pass
    return out


@router.get("/automations")
async def list_automations(session: Session, automations: AutomationsDep) -> list[AutomationOut]:
    rules = await session.scalars(select(AutomationRule).order_by(AutomationRule.created_at))
    last = await automations.last_runs(session)
    return [_automation_out(r, last.get(r.id), automations) for r in rules]


def _rule_data(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("trigger_kind") == "cron":
        data["event_filter"] = None
        data["cron_expr"] = " ".join(str(data.get("cron_expr") or "").split())
    elif data.get("trigger_kind") == "event":
        data["cron_expr"] = None
        flt: dict[str, Any] = data.get("event_filter") or {}
        data["event_filter"] = {k: v for k, v in flt.items() if v}
    automation.validate_rule(data)
    return data


@router.post("/automations", status_code=201)
async def create_automation(
    body: AutomationIn, session: Session, hub: HubDep, automations: AutomationsDep
) -> AutomationOut:
    await _check_refs(session, body.space_id, body.bot_id)
    data = _rule_data(body.model_dump())
    rule = await services.create(session, hub, AutomationRule, data, USER)
    return _automation_out(rule, None, automations)


@router.patch("/automations/{rule_id}")
async def update_automation(
    rule_id: str,
    body: AutomationPatch,
    session: Session,
    hub: HubDep,
    automations: AutomationsDep,
) -> AutomationOut:
    rule = await session.get(AutomationRule, rule_id)
    if rule is None:
        raise services.NotFoundError("automation not found")
    changes = body.model_dump(exclude_unset=True)
    await _check_refs(session, changes.get("space_id"), changes.get("bot_id"))
    merged = {
        "trigger_kind": rule.trigger_kind,
        "cron_expr": rule.cron_expr,
        "event_filter": rule.event_filter,
        **changes,
    }
    checked = _rule_data(merged)
    changes |= {k: checked[k] for k in ("cron_expr", "event_filter")}
    rule = await services.update(session, hub, AutomationRule, rule_id, changes, USER)
    last = (await automations.last_runs(session)).get(rule.id)
    return _automation_out(rule, last, automations)


@router.delete("/automations/{rule_id}", status_code=204)
async def delete_automation(rule_id: str, session: Session, hub: HubDep) -> Response:
    await services.delete(session, hub, AutomationRule, rule_id, USER)
    return Response(status_code=204)


@router.post("/automations/{rule_id}/run")
async def run_automation(rule_id: str, automations: AutomationsDep) -> AutomationRunOut:
    """Fires the rule now (trigger "test"), as if its cron or event had come."""
    run = await automations.fire(rule_id, "test", None, utcnow())
    return AutomationRunOut.model_validate(run)


@router.get("/automations/{rule_id}/runs")
async def automation_runs(rule_id: str, session: Session) -> list[AutomationRunOut]:
    rows = await session.scalars(
        select(AutomationRun)
        .where(AutomationRun.rule_id == rule_id)
        .order_by(AutomationRun.created_at.desc())
        .limit(20)
    )
    return [AutomationRunOut.model_validate(r) for r in rows]


# Notifications ---------------------------------------------------------------------------


async def _notifications_out(session: Session, notifier: Notifier) -> NotificationsOut:
    count = await session.scalar(select(func.count()).select_from(PushSubscription)) or 0
    return NotificationsOut(
        config=NotificationConfig.model_validate(await notifier.config(session)),
        vapid_public_key=await notifier.push.public_key(),
        subscriptions=count,
        mac_available=notifier.mac.available(),
    )


@router.get("/notifications")
async def get_notifications(session: Session, notifier: NotifierDep) -> NotificationsOut:
    return await _notifications_out(session, notifier)


@router.put("/notifications")
async def put_notifications(
    body: NotificationConfig, session: Session, hub: HubDep, notifier: NotifierDep
) -> NotificationsOut:
    await services.set_setting(session, hub, NOTIFY_SETTING, body.model_dump(), USER)
    return await _notifications_out(session, notifier)


@router.post("/notifications/subscriptions", status_code=201)
async def subscribe(
    body: PushSubscriptionIn, request: Request, session: Session, notifier: NotifierDep
) -> NotificationsOut:
    if not endpoint_allowed(body.endpoint, request.app.state.settings.push_hosts):
        raise services.ForbiddenError("not a known push service", "push_endpoint")
    async with services.write_lock(session):
        found = await session.scalar(
            select(PushSubscription).where(PushSubscription.endpoint == body.endpoint)
        )
        if found is None:
            session.add(
                PushSubscription(
                    endpoint=body.endpoint,
                    p256dh=body.keys.p256dh,
                    auth=body.keys.auth,
                    label=body.label,
                )
            )
        else:
            found.p256dh, found.auth, found.label = body.keys.p256dh, body.keys.auth, body.label
    return await _notifications_out(session, notifier)


@router.post("/notifications/subscriptions/delete")
async def unsubscribe(
    body: PushSubscriptionDelete, session: Session, notifier: NotifierDep
) -> NotificationsOut:
    async with services.write_lock(session):
        await session.execute(
            delete(PushSubscription).where(PushSubscription.endpoint == body.endpoint)
        )
    return await _notifications_out(session, notifier)


@router.post("/notifications/test")
async def test_notification(notifier: NotifierDep) -> NotifyTestOut:
    result = await notifier.send(
        t("Argos 알림 시험", "Argos test notification"),
        t("이 알림이 보이면 잘 연결된 거예요.", "If you can see this, notifications work."),
        "/settings",
    )
    return NotifyTestOut(
        push=int(result["push"]), failed=int(result["failed"]), mac=bool(result["mac"])
    )


# Backups ---------------------------------------------------------------------------------


async def _backups_out(backups: Backups) -> BackupsOut:
    return BackupsOut(
        keep=await backups.keep(),
        interval_hours=backups.settings.backup_interval_hours,
        backups=[
            BackupOut(name=b.name, size=b.size, created_at=b.created_at) for b in backups.list()
        ],
        last_error=backups.last_error,
    )


@router.get("/backups")
async def list_backups(backups: BackupsDep) -> BackupsOut:
    return await _backups_out(backups)


@router.post("/backups", status_code=201)
async def make_backup(backups: BackupsDep) -> BackupsOut:
    await backups.run()
    return await _backups_out(backups)


@router.put("/backups/config")
async def backup_config(
    body: BackupConfig, session: Session, hub: HubDep, backups: BackupsDep
) -> BackupsOut:
    await services.set_setting(session, hub, BACKUP_SETTING, {"keep": body.keep}, USER)
    return await _backups_out(backups)
