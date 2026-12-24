"""Where a text came from travels with it, and decides what a cloud model may be sent.

Everything that can end up in a prompt stores its `sources`: the ids of the spaces it came
from, plus the marks below. What a run writes gets the sources of all that was in its
prompt (`services` adds them to every write of a run, `outgoing` collects them), so a text
that quotes a quote is covered without anyone looking for quotations.

Nothing is decided when it is stored. `OPEN` says what is public now, and is the one rule:
`hidden` applies it to a set, `visible` to the rows of a query, and `outgoing.allow` to a
finished request right before it leaves."""

import re
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import ColumnElement, exists, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from argos.models import UNKNOWN, Base, EventLog, Space

# Never for a cloud model whatever the spaces are. LOCAL: the user did not write it (OS
# context). DELICATE: a turn with a sensitive word; the user's own words, so their own
# calendar may have it.
LOCAL = "local"
DELICATE = "sensitive"
MARKS = frozenset((LOCAL, DELICATE, UNKNOWN))

SENSITIVE = re.compile(
    r"비밀번호|패스워드|password|passwd|주민(등록)?번호|계좌|카드\s?번호|여권|진단|병원|처방|"
    r"api[\s_-]?key|secret|token|ssn|social security",
    re.I,
)

# A text of unknown origin could be from any space: public only if none was ever private.
_was_private = or_(
    exists().where(Space.private.is_(True)),
    exists().where(
        EventLog.object_type == "space",
        EventLog.kind == "object.deleted",
        EventLog.before_json["private"].as_boolean().is_(True),
    ),
)
# What is public now. A deleted space is not in it, nor are LOCAL and DELICATE.
OPEN = union_all(
    select(Space.id).where(Space.private.is_(False)),
    select(literal(UNKNOWN)).where(~_was_private),
)


async def hidden(session: AsyncSession, sources: Iterable[str]) -> set[str]:
    """Those of `sources` that keep a text off cloud models now."""
    asked = set(sources)
    return asked - set(await session.scalars(OPEN)) if asked else asked


def visible(model: type[Base]) -> ColumnElement[bool]:
    """`hidden` for the rows of a query: those a cloud model may see. In the reading query
    itself, so that a space made private meanwhile never leaks."""
    source = func.json_each(model.__table__.c.sources).table_valued("value")
    kept = select(source.c.value).where(source.c.value.not_in(OPEN))
    return ~kept.correlate(model.__table__).exists()


def place(item: Base | Mapping[str, Any]) -> set[str]:
    """The spaces an item is in or was said in, by its fields."""

    def field(name: str) -> Any:
        return item.get(name) if isinstance(item, Mapping) else getattr(item, name, None)

    found = {field("space_id"), field("source_space_id")}
    scope = field("scope")
    if scope and scope != "main":  # a memory of a space, or of a bot (never public)
        found.add(str(scope).removeprefix("space:"))
    return {i for i in found if isinstance(i, str)}


def of(item: Any) -> set[str]:
    """Where a stored item came from."""
    return set(item.sources) | place(item)


def typed(text: str) -> set[str]:
    """What the user's own words add to the space they wrote them in."""
    return {DELICATE} if SENSITIVE.search(text) else set()


async def may_leave(session: AsyncSession, item: Any, *, own_space: bool = False) -> bool:
    """Whether an item's text may leave this Mac by another way than a model: iCloud, GitHub,
    Web Push, a notice, an export. The same rule, from its sources and the spaces as they are
    now. `own_space`: it goes to a place the user connected for the items of that very space
    (their own calendar), so the item's own space may be private and sensitive words are no
    reason to stay. What it took from OS context, from another private space or from nobody
    knows where still stays."""
    allowed = place(item) | {DELICATE} if own_space else set[str]()
    return not await hidden(session, of(item) - allowed)
