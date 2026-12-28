"""The permission mode `full_auto` (전부 자동): the only one in which a run deletes without
asking. It counts only while the user allows it in the settings (off by default), in a space
they set to it themself since then, and for a run they started. Everywhere else a stored
`full_auto` works and shows as `auto_edit`."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from argos import services
from argos.models import AgentRun, Bot, Space
from argos.schemas import BotOut, FullAutoConfig, SpaceOut
from argos.ws import Hub

FULL, NEXT = "full_auto", "auto_edit"


async def allowed(session: AsyncSession) -> bool:
    saved = await services.get_setting(session, services.FULL_AUTO_SETTING)
    return FullAutoConfig.model_validate(saved or {}).allowed


async def allow(session: AsyncSession, hub: Hub, on: bool, actor: str) -> None:
    """Whoever chose the mode before it was allowed did not choose deleting without being
    asked: switching it on takes those choices back, in the same transaction."""
    async with services.write_lock(session):
        if on and not await allowed(session):
            for model in (Space, Bot):
                old = await session.scalars(select(model.id).where(model.permission_mode == FULL))
                for item in old.all():
                    changes = {"permission_mode": NEXT}
                    await services.update(session, hub, model, item, changes, "system")
        value = FullAutoConfig(allowed=on).model_dump()
        await services.set_setting(session, hub, services.FULL_AUTO_SETTING, value, actor)


async def check(session: AsyncSession, mode: str | None) -> None:
    """Before a space's or bot's mode is saved, under the same write lock."""
    if mode == FULL and not await allowed(session):
        raise services.ConflictError("full_auto is not allowed in the settings", "full_auto_locked")


async def shown[T: (SpaceOut, BotOut)](session: AsyncSession, *items: T) -> list[T]:
    """The mode each one works in, which is not always the stored one."""
    if any(i.permission_mode == FULL for i in items) and not await allowed(session):
        for item in items:
            if item.permission_mode == FULL:
                item.permission_mode = NEXT
    return list(items)


async def may_delete(session: AsyncSession, run: AgentRun) -> bool:
    """Whether this run may delete without asking, as things are now: the setting and the
    modes may have changed since it started."""
    if run.permission_mode != FULL or not await allowed(session):
        return False
    space = await session.get(Space, run.space_id or "", populate_existing=True)
    bot = await session.get(Bot, run.bot_id or "", populate_existing=True)
    return (
        space is not None
        and space.permission_mode == FULL
        and (bot is None or bot.permission_mode in (None, FULL))
    )
