"""The tools that change an item, natively and over MCP: the order their arguments are given
to a model in."""

from typing import Any

from test_images import app_client  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_os import rpc

from argos.tools import core_tools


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
