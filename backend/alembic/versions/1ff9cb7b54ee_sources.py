"""sources: where every text came from

Revision ID: 1ff9cb7b54ee
Revises: b26c8d5c8c70
Create Date: 2026-12-24 17:17:46.140111

"""

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any, cast

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1ff9cb7b54ee"
down_revision: str | Sequence[str] | None = "b26c8d5c8c70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "agent_run",
    "approval",
    "context_summary",
    "draft",
    "draft_comment",
    "dream_suggestion",
    "event",
    "follow_up",
    "memory",
    "message",
    "task",
)
# As privacy.py had them when this was written.
LOCAL, UNKNOWN = "local", "unknown"
SENSITIVE = re.compile(
    r"비밀번호|패스워드|password|passwd|주민(등록)?번호|계좌|카드\s?번호|여권|진단|병원|처방|"
    r"api[\s_-]?key|secret|token|ssn|social security",
    re.I,
)
HISTORY = 30  # the earlier messages a turn was sent, up to 0.4.3
# Tools whose results name the spaces they are from, or tell nothing.
KNOWN = frozenset(
    "list_spaces list_tasks create_task update_task delete_task list_events create_event "
    "update_event delete_event ask_decision create_draft propose_draft_edit "
    "schedule_follow_up remember recall search_knowledge render_artifact".split()
)


def upgrade() -> None:
    """Upgrade schema."""
    for table in TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(
                sa.Column("sources", sa.JSON(), server_default=f'["{UNKNOWN}"]', nullable=False)
            )
    find_sources(op.get_bind())


class Past:
    """What was written before, read back turn by turn in the order it happened. Sets are
    shared, not copied: what a run learns later also counts for what it wrote before."""

    def __init__(self, db: sa.Connection) -> None:
        self.db = db
        self.runs: dict[str, set[str]] = defaultdict(set)
        self.messages: dict[str, set[str]] = defaultdict(set)
        # Any other item, by id: its own space and the runs that wrote it.
        self.items: dict[str, list[set[str]]] = defaultdict(list)
        self.page: list[set[str]] = []  # the runs that used the one browser there was

    def rows(self, query: str) -> list[Any]:
        """Any text as well: a byte that is no UTF-8 is replaced, not an error."""

        def text(raw: bytes) -> str:
            return raw.decode(errors="replace")

        driver: Any = self.db.connection.driver_connection
        before, driver.text_factory = driver.text_factory, text
        try:
            return list(self.db.execute(sa.text(query)))
        finally:
            driver.text_factory = before

    def of(self, item_id: object) -> set[str]:
        return set[str]().union(*self.items.get(str(item_id), ()))

    def save(self, table: str, sources: Iterable[tuple[str, set[str]]]) -> None:
        for item_id, found in sources:
            self.db.execute(
                sa.text(f"UPDATE {table} SET sources = :s WHERE id = :i"),
                {"s": json.dumps(sorted(found)), "i": item_id},
            )


def _json(raw: Any) -> Any:
    """What was stored, or None when that is nothing readable."""
    try:
        return json.loads(raw) if isinstance(raw, str | bytes) else raw
    except (ValueError, RecursionError):
        return None


def _dict(raw: Any) -> dict[str, Any]:
    value = _json(raw)
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _spaces(item: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for name in ("space_id", "source_space_id", "scope"):
        value = item.get(name)
        if isinstance(value, str):
            found.add(value.removeprefix("space:") if name == "scope" else value)
        elif value is not None:  # no name of a space
            found.add(UNKNOWN)
    return found - {"", "main"}


def find_sources(db: sa.Connection) -> None:
    """Works out, from what each turn is known to have been told, where everything stored
    came from. Where that cannot be told it says unknown: off cloud models as long as there
    is, or was, a private space it could be from."""
    past = Past(db)
    db.execute(sa.text("DELETE FROM context_summary"))  # derived: written again when needed
    for table, extra in (
        ("task", ""),
        ("event", ""),
        ("follow_up", ""),
        ("draft", ""),
        ("memory", ", source_space_id, scope"),
    ):
        column = "NULL" if table == "memory" else "space_id"
        for row in past.rows(f"SELECT id, {column} AS space_id{extra} FROM {table}"):
            past.items[row.id].append(_spaces(dict(row._mapping)))
    comments = past.rows("SELECT id, draft_id FROM draft_comment")
    for item_id, draft_id in comments:
        past.items[item_id] = past.items[draft_id]
    _messages(past)
    past.save("agent_run", past.runs.items())
    past.save("message", past.messages.items())
    _rest(past, [i for i, _ in comments])


def _messages(past: Past) -> None:
    asked: dict[str, list[Any]] = defaultdict(list)  # message -> its runs
    runs: dict[str, Any] = {}
    for run in past.rows(
        "SELECT id, space_id, message_id, router_decision_json AS decision FROM agent_run "
        "ORDER BY created_at"
    ):
        runs[run.id] = run
        asked[run.message_id].append(run)
        past.runs[run.id].update([run.space_id] if run.space_id else [])
    steps: dict[str, list[Any]] = defaultdict(list)
    for step in past.rows(
        "SELECT id, run_id, kind, tool_name, result_json AS result FROM agent_run_step "
        "ORDER BY created_at, seq"
    ):
        steps[step.run_id].append(step)
        if step.kind == "tool_call":
            past.items[step.id].append(past.runs[step.run_id])  # an artifact is its call
    quotes = _Quotes(past)
    talks: dict[tuple[str, str | None], list[str]] = defaultdict(list)
    for message in past.rows(
        "SELECT id, space_id, thread_id, role, body, run_id FROM message ORDER BY created_at, id"
    ):
        found = past.messages[message.id]
        found.add(message.space_id)
        talk = talks[(message.space_id, message.thread_id)]
        if message.role != "system":
            talk.append(message.id)
        if message.role == "assistant":
            if message.run_id in runs:
                # The run's own set, which it may still add to.
                past.runs[message.run_id].update(found)
                past.messages[message.id] = past.runs[message.run_id]
            else:
                found.update(quotes.find(message) or {UNKNOWN})
            continue
        if message.role == "user":
            found.update(quotes.find(message))
            if SENSITIVE.search(str(message.body or "")):
                found.add(LOCAL)
        for run in asked.pop(message.id, []):
            told = past.runs[run.id]
            _run(past, run, talk[:-1][-HISTORY:], steps.pop(run.id, []), told | found)
            found.update(told)
    for message_id, rest in asked.items():  # their question is gone
        for run in rest:
            _run(past, run, [], steps.pop(run.id, []), {UNKNOWN} if message_id else set())


def _run(past: Past, run: Any, before: list[str], steps: list[Any], start: set[str]) -> None:
    told = past.runs[run.id]
    told.update(start)
    decision = _dict(run.decision)
    if run.decision and not decision:
        told.add(UNKNOWN)
    private = bool(decision.get("private"))
    if (
        (decision.get("local_only") and not private)
        or _dict(decision.get("classification")).get("privacy") == "sensitive"
        or decision.get("os_context")
    ):
        told.add(LOCAL)
    for message_id in before:
        earlier = past.messages[message_id]
        # A cloud model was never sent the turns that were kept local.
        if not (decision.get("locality") == "cloud" and LOCAL in earlier):
            told.update(earlier)
    opened = False  # a page of its own, not one from before
    kinds = [step.kind for step in steps]
    if kinds.count("tool_result") < kinds.count("tool_call"):
        told.add(UNKNOWN)  # what the others gave is not there
    for step in steps:
        if step.kind != "tool_result":
            continue
        result = _json(step.result)
        listed = cast(list[Any], result if isinstance(result, list) else [result])
        items = [cast(dict[str, Any], i) for i in listed if isinstance(i, dict)]
        failed = isinstance(result, dict) and "error" in result
        tool = str(step.tool_name)
        if tool.startswith("browser_"):
            # A step that failed may name a page too, and nobody knows where it left the
            # browser. So does going back.
            opened = (
                bool(items)
                and not failed
                and (tool == "browser_open" or (opened and tool != "browser_back"))
            )
            if not opened:  # another run's page, or one the user went to
                told.update({UNKNOWN}.union(*past.page))
            past.page.append(told)
        elif tool == "os_context":
            told.add(LOCAL)
        elif tool not in KNOWN or len(items) < len(listed):
            told.add(UNKNOWN)
        if tool not in KNOWN or failed:  # an error of these only repeats the call
            continue
        for item in items:
            _item(past, told, tool, item)


# Their results hold nothing but the call's own words.
OWN = frozenset("delete_task delete_event ask_decision render_artifact".split())


def _item(past: Past, told: set[str], tool: str, item: dict[str, Any]) -> None:
    found = _spaces(item)
    item_id = item.get("id") or item.get("comment_id")
    if tool == "list_spaces" and isinstance(item_id, str):
        found.add(item_id)
    known = isinstance(item_id, str) and item_id in past.items
    told.update(found | (past.of(item_id) if known else set[str]()))
    if not (found or known or tool in OWN):
        told.add(UNKNOWN)
    if isinstance(item_id, str) and not tool.startswith(("list_", "recall", "search_")):
        past.items[item_id].append(told)


class _Quotes:
    """Messages Argos put together from something stored: their words are not the user's."""

    def __init__(self, past: Past) -> None:
        self.past = past
        self.starts: list[tuple[str, str]] = []  # how such a message starts, what it quotes
        for item_id, prompt in past.rows("SELECT id, prompt FROM follow_up"):
            self.starts += [(f"{s} {prompt}", item_id) for s in ("후속 질문:", "[후속 질문]")]
        for run_id, raw in past.rows(
            "SELECT run_id, payload_json FROM approval WHERE action = 'decision'"
        ):
            question = _dict(raw).get("question")
            if question and run_id:
                self.starts.append((f"[결정] {question}", run_id))
                past.items[run_id].append(past.runs[run_id])
        self.opened: dict[str, tuple[str | None, str | None]] = {
            i: (message_id, step_id)
            for i, message_id, step_id in past.rows(
                "SELECT id, source_message_id, source_step_id FROM draft"
            )
        }
        self.dreams = {p for (p,) in past.rows("SELECT prompt FROM dream_suggestion")}
        self.fired = {
            message_id: (object_type, object_id, [_dict(before), _dict(after)])
            for message_id, object_type, object_id, before, after in past.rows(
                "SELECT r.message_id, e.object_type, e.object_id, e.before_json, e.after_json "
                "FROM automation_run r JOIN event_log e ON e.seq = r.event_seq "
                "WHERE r.trigger = 'event' AND r.message_id IS NOT NULL"
            )
        }
        self.timed = {
            i
            for (i,) in past.rows("SELECT message_id FROM automation_run WHERE trigger != 'event'")
        }

    def draft(self, draft_id: str) -> set[str]:
        """With the message or artifact it was opened from."""
        message_id, step_id = self.opened.get(draft_id, ("gone", None))
        found = self.past.of(draft_id) | (self.past.of(step_id) if step_id else set[str]())
        return found | (self.past.messages.get(message_id, {UNKNOWN}) if message_id else set())

    def find(self, message: Any) -> set[str]:
        body = str(message.body or "")
        found: set[str] = set()
        for start, item_id in self.starts:
            if body.startswith(start):
                found |= self.past.of(item_id)
        if body.startswith(("[초안 수정 요청]", "[검토 요청")):
            asked = re.search(r"\(draft_id ([\w-]+)", body)
            found |= self.draft(asked[1]) if asked else {UNKNOWN}
        if body in self.dreams:
            found.add(UNKNOWN)
        if message.id in self.fired:
            object_type, object_id, states = self.fired[message.id]
            for data in states:
                found |= _spaces(data)
            if object_type == "message":
                found |= self.past.messages.get(object_id, {UNKNOWN})
            else:
                found |= self.past.of(object_id) or {UNKNOWN}
        elif body.startswith("[자동화 ·") and message.id not in self.timed:
            found.add(UNKNOWN)  # its record is gone
        return found


def _rest(past: Past, comments: list[str]) -> None:
    def runs(run_id: str | None) -> set[str]:
        return past.runs.get(run_id, {UNKNOWN}) if run_id else set()

    def messages(message_id: str | None) -> set[str]:
        return past.messages.get(message_id, {UNKNOWN}) if message_id else set()

    past.save(
        "task",
        [
            (i, past.of(i) | runs(run_id) | messages(message_id))
            for i, run_id, message_id in past.rows("SELECT id, run_id, source_message_id FROM task")
        ],
    )
    past.save("event", [(i, past.of(i)) for (i,) in past.rows("SELECT id FROM event")])
    past.save("follow_up", [(i, past.of(i)) for (i,) in past.rows("SELECT id FROM follow_up")])
    past.save(
        "memory",
        [
            (i, past.of(i) | messages(message_id))
            for i, message_id in past.rows("SELECT id, source_message_id FROM memory")
        ],
    )
    quotes = _Quotes(past)
    past.save("draft", [(i, quotes.draft(i)) for i in quotes.opened])
    past.save("draft_comment", [(i, past.of(i) or {UNKNOWN}) for i in comments])
    past.save(
        "approval",
        [
            (i, runs(run_id))
            for i, run_id in past.rows("SELECT id, run_id FROM approval WHERE run_id IS NOT NULL")
        ],
    )


def downgrade() -> None:
    """Downgrade schema."""
    for table in reversed(TABLES):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_column("sources")
