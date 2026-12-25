"""The tools that change an item, natively and over MCP: the order their arguments are given
to a model in, a call that changes nothing, and one that does."""

from typing import Any

import pytest
from test_agents import API, space
from test_images import app_client  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_os import rpc, tool
from test_tool_times import runs

from argos.tools import core_tools

KINDS = {"task": ("due_at", "status", "done"), "event": ("starts_at", "location", "library")}
START = "2027-01-01T09:00:00+09:00"


def required_first(schema: dict[str, Any], before: list[str]) -> bool:
    """Required arguments first, and otherwise the order the class has them in."""
    required = schema.get("required", [])
    rest = [n for n in before if n not in required]
    return list(schema.get("properties", {})) == [n for n in before if n in required] + rest


def test_every_tool_gives_its_required_arguments_first(app_client: Any) -> None:  # noqa: F811
    tools = core_tools()
    order = {name: list(t.params.model_fields) for name, t in tools.tools.items()}
    for spec in tools.specs():
        assert required_first(spec.parameters, order[spec.name]), spec.name
    assert next(iter(tools.tools["update_task"].fields)) == "task_id"

    served = rpc(app_client[1], "tools/list", {})["result"]["tools"]
    assert {"update_task", "update_event"} <= {t["name"] for t in served}
    for given in served:
        assert required_first(given["inputSchema"], order[given["name"]]), given["name"]


@pytest.fixture(params=["native", "mcp"])
def caller(request: pytest.FixtureRequest, app_client: Any) -> Any:  # noqa: F811
    """(client, a space, call): `call` gives (whether it failed, the result or the error)."""
    app, client = app_client
    home = space(client, "home")["id"]
    run = runs(app, client, home, "Asia/Seoul")

    def native(name: str, args: dict[str, Any]) -> tuple[bool, Any]:
        out = run(name, **args)
        return "error" in out, out.get("error", out)

    def mcp(name: str, args: dict[str, Any]) -> tuple[bool, Any]:
        return tool(client, name, args)

    return client, home, native if request.param == "native" else mcp


@pytest.mark.parametrize("kind", KINDS)
def test_an_update_changes_what_it_names_and_nothing_else(caller: Any, kind: str) -> None:
    client, home, call = caller
    when, field, value = KINDS[kind]
    body = {"space_id": home, "title": "report", "notes": "keep", when: START}
    made = client.post(f"{API}/{kind}s", json=body).json()

    def stored() -> dict[str, Any]:
        (item,) = client.get(f"{API}/{kind}s").json()
        return {k: v for k, v in item.items() if k != "updated_at"}

    before, log = stored(), len(client.get(f"{API}/events-log").json())
    item = {f"{kind}_id": made["id"]}
    for empty in (item, {**item, "space_id": home}):
        failed, said = call(f"update_{kind}", empty)
        assert failed and "nothing was changed" in said
        assert "title" in said and field in said and when in said  # what can be given
    assert stored() == before and len(client.get(f"{API}/events-log").json()) == log

    failed, out = call(f"update_{kind}", {**item, field: value})
    assert not failed and out[field] == value
    assert stored() == {**before, field: value}
    # The same again is what was asked for, not a mistake.
    assert call(f"update_{kind}", {**item, field: value})[0] is False
    # Null, given, empties a field.
    failed, out = call(f"update_{kind}", {**item, "notes": None})
    assert not failed and out["notes"] is None and out[when] == START
    # Another space alone is a change.
    other = space(client, "other")["id"]
    failed, out = call(f"update_{kind}", {**item, "space_id": other})
    assert not failed and out["space_id"] == other


@pytest.mark.parametrize("kind", KINDS)
def test_the_run_argos_adds_is_no_change(app_client: Any, kind: str) -> None:  # noqa: F811
    app, client = app_client
    home = space(client, "home")["id"]
    run = runs(app, client, home, "Asia/Seoul", run_id="run", bot_id="bot")
    made = run(f"create_{kind}", title="report", **{KINDS[kind][0]: START})
    out = run(f"update_{kind}", **{f"{kind}_id": made["id"]})
    assert out["code"] == "nothing_to_change"
