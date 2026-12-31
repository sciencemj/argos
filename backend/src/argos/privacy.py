"""Where a text came from travels with it, and decides what a cloud model may be sent.

Everything that can end up in a prompt stores its `sources`: the ids of the spaces it came
from, plus the two marks below. What a run writes gets the sources of all that was in its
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

# Never for a cloud model whatever the spaces are: OS context, sensitive content.
LOCAL = "local"
MARKS = frozenset((LOCAL, UNKNOWN))

SENSITIVE = re.compile(
    r"비밀번호|패스워드|password|passwd|주민(등록)?번호|계좌|카드\s?번호|여권|진단|병원|처방|"
    r"api[\s_-]?key|secret|token|ssn|social security|"
    r"(?<![a-z])(passcodes?|passphrases?|pin (number|code)s?|national id|resident registration|"
    r"(bank|savings|my checking) accounts?|(account|routing|card) numbers?|iban|passports?|"
    r"diagnos[ei]s|diagnosed with|hospitals?|clinics?|my doctor|doctor(['’]?s)? appointments?|"
    r"prescriptions?|prescribed)(?![a-z])",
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
# What is public now. A deleted space is not in it, nor is LOCAL.
OPEN = union_all(
    select(Space.id).where(Space.private.is_(False)),
    select(literal(UNKNOWN)).where(~_was_private),
)


async def hidden(session: AsyncSession, sources: Iterable[str]) -> set[str]:
    """Those of `sources` that keep a text off cloud models now."""
    asked = set(sources)
    return asked - set(await session.scalars(OPEN)) if asked else asked


def visible(model: type[Base], *also: str) -> ColumnElement[bool]:
    """`hidden` for the rows of a query: those a cloud model may see. In the reading query
    itself, so that a space made private meanwhile never leaks. `also`: sources that count as
    public here; never for a cloud model."""
    source = func.json_each(model.__table__.c.sources).table_valued("value")
    kept = select(source.c.value).where(source.c.value.not_in(OPEN), source.c.value.not_in(also))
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
    return {LOCAL} if SENSITIVE.search(text) else set()
