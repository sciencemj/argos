"""Which steps of thinking each connection and model offers, and what is sent for them."""

from pathlib import Path
from typing import Any

import pytest
from fakes import QWEN4_STEPS

from argos.efforts import Efforts, Steps, apply_effort
from argos.models import ModelProvider
from argos.runtime import (
    ClaudeCodeAdapter,
    CodexAdapter,
    Effort,
    MlxChatLLM,
    MlxLocalRuntime,
    OpenAIChatLLM,
)


def of(kind: str, model: str, runtime: MlxLocalRuntime | None = None, **more: Any) -> Steps:
    provider = ModelProvider(kind=kind, model_id=model, **more)
    return Efforts(runtime or MlxLocalRuntime()).of(provider, model)


def test_an_in_app_model_offers_what_its_template_reads(tmp_path: Path) -> None:
    made: dict[str, str] = {}
    templates = {
        "steps": QWEN4_STEPS,
        "switch": "{% if enable_thinking %}<think>{% endif %}",
        "plain": "{{ messages }}",
    }
    for name, text in templates.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "chat_template.jinja").write_text(text)
        made[name] = str(tmp_path / name)
    # Also from where older models keep it.
    (tmp_path / "older").mkdir()
    (tmp_path / "older" / "tokenizer_config.json").write_text(
        '{"chat_template": "enable_thinking"}'
    )
    runtime = MlxLocalRuntime()
    runtime.thinks = lambda folder: folder == made["steps"]
    named = of("mlx_local", made["steps"], runtime)
    assert named == Steps(["off", "low", "high", "xhigh"], "high")
    assert named.take("on") and named.take("xhigh") and not named.take("medium")
    assert of("mlx_local", made["switch"], runtime) == Steps(["off", "on"], "off")
    assert of("mlx_local", str(tmp_path / "older"), runtime) == Steps(["off", "on"], "off")
    assert of("mlx_local", made["plain"], runtime) == Steps()
    assert not of("mlx_local", made["plain"], runtime).take("on")


@pytest.mark.parametrize("effort", ["off", "on", "low", "high", "xhigh", None])
def test_what_is_told_to_the_template_never_contradicts_itself(effort: Any) -> None:
    jinja2 = pytest.importorskip("jinja2")

    def refuse(text: str) -> None:
        raise AssertionError(text)

    llm = MlxChatLLM(MlxLocalRuntime(), "m")
    llm.runtime.thinks = lambda _m: True
    apply_effort(llm, effort)
    options: dict[str, Any] = {"enable_thinking": llm.thinking}
    if llm.effort:
        options["reasoning_effort"] = llm.effort
    template = jinja2.Environment().from_string(QWEN4_STEPS)
    shown = template.render(raise_exception=refuse, **options).strip()
    assert shown == {"on": "high", None: "high"}.get(effort, effort)


def test_the_other_kinds_take_what_their_own_options_know() -> None:
    assert of("claude_code", "opus").steps == ["low", "medium", "high", "xhigh", "max"]
    assert of("codex", "gpt-5") == Steps(["low", "medium", "high"])
    every: list[Effort] = ["off", "low", "medium", "high"]
    assert of("strata", "m") == Steps(every)
    assert of("strata", "m", config_json={"reasoning_effort": "none"}) == Steps(every, "off")
    strata = OpenAIChatLLM(Any, "m", reasoning_effort="high")  # pyright: ignore[reportArgumentType]
    apply_effort(strata, "off")
    codex, claude = CodexAdapter("gpt-5"), ClaudeCodeAdapter("sonnet")
    apply_effort(codex, "low")
    apply_effort(claude, "max")
    assert strata.reasoning_effort == "none"
    assert codex.argv()[-3:] == ["--effort", "low", "-"]
    assert claude.argv("")[-2:] == ["--effort", "max"]
