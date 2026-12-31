"""How much a model can be sent: its context window, the room left in it for the chat's
history, and the bound on what a tool loop adds during one turn. Tokens are estimated from
the text (no provider offers one tokenizer), on the high side."""

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import httpx2

from argos import services
from argos.i18n import t
from argos.mlx_models import ram_bytes
from argos.models import ModelProvider
from argos.providers import DEFAULT_URLS, LocalityProbe, ollama_root
from argos.runtime import (
    CONTEXT,
    LLM,
    Completion,
    MlxChatLLM,
    Msg,
    OpenAIChatLLM,
    ToolCall,
    ToolSpec,
    on_ssd,
)

log = logging.getLogger(__name__)

# No turn is planned larger than this, however large the window: every step of a tool loop
# sends (and bills) all of it again. Also the window taken for Anthropic, OpenAI's own API
# and the two CLIs, whose current models all have more and which do not say how much.
MAX_WINDOW = 100_000
UNKNOWN = {"cloud": 32_768, "lan": 16_384, "device": 16_384}  # a server that does not say
ANSWER = 16_000  # kept free for the answer, at most a quarter of the window
MIN_HISTORY = 1_000
# In-app MLX: the prompt is bounded by memory, not by the model's window (262,144 for
# Qwen3.5). An eighth of the Mac's memory may hold the prompt's K/V, of which two copies
# exist at once (prompt_memo.py keeps one).
MLX_PROMPT = (12_288, 32_768)
PICTURE = 1_500

STUB = "[Argos left this older tool result out to save room. Call the tool again if needed.]"
STUB_DONE = "[Argos left this older tool result out to save room. The call ran: do not repeat it.]"
NOTE = "\n\n[Argos: "  # what the loop adds under a result; a result is JSON, so never in it
CUT = " … [Argos cut this result here to save room.]"

_seen: dict[tuple[str, str], int] = {}  # Ollama's windows, for while the model is unloaded


@dataclass(frozen=True)
class Room:
    prompt: int  # tokens of one whole request
    history: int  # of that, for the messages of earlier turns and the question
    window: int | None = None  # what the model really has, answer included, when it is known


class TooLongError(services.KernelError):
    """The code comes first in the text: a stored run keeps only the text, and the screen
    picks its wording by it."""

    code = "context_too_small"

    def __init__(self) -> None:
        super().__init__(
            "context_too_small: "
            + t(
                "이 모델이 한 번에 읽을 수 있는 길이보다 대화가 길어요. "
                "메시지를 줄이거나 컨텍스트가 더 큰 모델을 골라 주세요.",
                "This conversation is longer than the model can read at once. "
                "Shorten your message or pick a model with a larger context.",
            )
        )


def tokens(text: str) -> int:
    """A Korean letter counts as one token, three Latin ones as one."""
    return len(text.encode()) // 3 + 1


def clip(text: str, limit: int) -> str:
    """The start of `text`, at most `limit` tokens of it."""
    return text.encode()[: max(limit, 0) * 3].decode(errors="ignore")


def _written(text: str, calls: Sequence[ToolCall]) -> int:
    return tokens(text + "".join(json.dumps(c.arguments, ensure_ascii=False) for c in calls))


def size(m: Msg) -> int:
    pictures = PICTURE * (len(m.images) + len(m.pictures))
    return _written(m.content + m.thoughts, m.tool_calls) + pictures


def used(completion: Completion, asked: int) -> int:
    """What one request took with its answer: the provider's count of the prompt, else
    `asked`, our estimate. Of the answer only what the next request holds again: providers
    count hidden reasoning as output too."""
    answer = _written(completion.text + completion.thoughts, completion.tool_calls)
    if completion.summed or not completion.input_tokens:
        return asked + answer
    return completion.input_tokens + min(answer, completion.output_tokens or answer)


def spec_tokens(specs: Sequence[ToolSpec]) -> int:
    texts = [json.dumps([s.name, s.description, s.parameters], ensure_ascii=False) for s in specs]
    return tokens("".join(texts))


async def room(
    provider: ModelProvider, model_id: str, llm: LLM, probe: LocalityProbe, fixed: int
) -> Room:
    """`fixed`: the tokens of the system prompt and the tools. Half of what they and the
    answer leave is for history, the other half for the tool results of this turn."""
    known = None
    if isinstance(llm, MlxChatLLM):
        prompt = mlx_prompt(llm.model, llm.answer_tokens, ram_bytes(), llm.context)
    else:
        known = await _window(provider, model_id, llm, probe)
        window = min(known or UNKNOWN[probe(provider, model_id)], MAX_WINDOW)
        known = known if known != MAX_WINDOW else None  # stands for "more than we plan with"
        asked = (provider.config_json or {}).get("max_tokens")
        prompt = window - min(int(asked or ANSWER), window // 4)
    return Room(prompt, max((prompt - fixed) // 2, MIN_HISTORY), known)


def fitting(room: Room, system: int, specs: Sequence[ToolSpec]) -> tuple[Room, Sequence[ToolSpec]]:
    """The tools to offer: all of them, or in a small window the first ones (tasks and
    events) in half of the prompt, so that the conversation still has room."""
    if system + spec_tokens(specs) + 2 * MIN_HISTORY <= room.prompt:
        return room, specs
    if system + MIN_HISTORY > room.prompt:
        raise TooLongError()
    kept = list(specs)
    while kept and system + spec_tokens(kept) > room.prompt // 2:
        kept.pop()
    left = room.prompt - system - spec_tokens(kept)
    return replace(room, history=max(left // 2, MIN_HISTORY)), kept


def mlx_prompt(folder: str, answer: int, ram: int, chosen: int = CONTEXT) -> int:
    low, high = MLX_PROMPT
    if on_ssd(folder):
        return chosen  # by the user, who is shown what it takes
    try:
        raw: Any = json.loads((Path(folder) / "config.json").read_text())
        config: dict[str, Any] = raw.get("text_config") or raw
        heads = int(config["num_attention_heads"])
        head = int(config.get("head_dim") or config["hidden_size"] // heads)
        kinds = cast(list[str] | None, config.get("layer_types"))
        # Only full attention grows with the prompt; the other kinds hold a fixed state.
        layers = kinds.count("full_attention") if kinds else int(config["num_hidden_layers"])
        per_token = layers * 2 * int(config.get("num_key_value_heads") or heads) * head * 2
        window = int(config.get("max_position_embeddings") or high + answer)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return low
    fits = ram // 8 // (2 * max(per_token, 1))
    return min(max(low, min(fits, high)), max(window - answer, window // 2))


async def _window(
    provider: ModelProvider, model_id: str, llm: LLM, probe: LocalityProbe
) -> int | None:
    """`config_json.context_tokens` if the connection has one, else what its server says, if
    it does."""
    if isinstance(own := (provider.config_json or {}).get("context_tokens"), int) and own > 0:
        return own
    if provider.kind in ("anthropic", "claude_code", "codex"):
        return MAX_WINDOW
    if provider.kind == "openai" and provider.base_url in (None, "", DEFAULT_URLS["openai"]):
        return MAX_WINDOW
    try:
        if provider.kind == "ollama":
            root = ollama_root(provider.base_url)
            key = (root, model_id)
            if found := await _ollama(root, model_id, probe):
                _seen[key] = found
            return _seen.get(key)
        if isinstance(llm, OpenAIChatLLM):
            return await _listed(llm, model_id)
    except Exception as exc:  # down or something else than expected: the turn goes on
        log.info("context window of %s unknown: %s", model_id, type(exc).__name__)
    return None


async def _ollama(root: str, model_id: str, probe: LocalityProbe) -> int | None:
    """The window a loaded model runs with (it depends on the server's settings and memory,
    and Ollama silently drops what does not fit), else the one its Modelfile sets."""
    names = {model_id, model_id if ":" in model_id else f"{model_id}:latest"}
    async with httpx2.AsyncClient(transport=probe.transport, timeout=2.0) as http:
        response = await http.get(f"{root}/api/ps")
        if response.is_success:
            for row in cast(list[dict[str, Any]], response.json().get("models") or []):
                if row.get("name") in names and row.get("context_length"):
                    return int(row["context_length"])
        response = await http.post(f"{root}/api/show", json={"model": model_id})
        if response.is_success:
            if thinking := response.json().get("thinking"):
                probe.thinking[root, model_id] = thinking
            for line in str(response.json().get("parameters") or "").splitlines():
                name, _, value = line.strip().partition(" ")
                if name == "num_ctx":
                    return int(value)
    return None


async def _listed(llm: OpenAIChatLLM, model_id: str) -> int | None:
    """What compatible servers add to their model list: vLLM, OpenRouter, Groq, llama.cpp."""
    page = await llm.client.with_options(timeout=3.0, max_retries=0).models.list()
    for model in page.data:
        if model.id == model_id:
            extra = model.model_extra or {}
            meta: Any = extra.get("meta")
            values = [extra.get(k) for k in ("max_model_len", "context_length", "context_window")]
            values.append(cast(dict[str, Any], meta).get("n_ctx") if isinstance(meta, dict) else 0)
            return next((v for v in values if isinstance(v, int) and v > 0), None)
    return None


def bound(messages: list[Msg], limit: int, reads: set[str]) -> list[ToolCall]:
    """Keeps a growing tool loop within `limit` tokens: the oldest thoughts of the model are
    left out, then older tool results (both down to three quarters, so that it does not happen
    at every step and an in-app model can reuse what it read), then the newest ones are cut to
    share what is left. Returns the calls to `reads` whose result was left out: only those may
    be made again."""
    total = sum(map(size, messages))
    gone: list[ToolCall] = []
    if total <= limit:
        return gone
    for i, m in enumerate(messages):
        if m.thoughts and total > limit * 3 // 4:
            messages[i] = replace(m, thoughts="")
            total -= size(m) - size(messages[i])
    if total <= limit:
        return gone
    newest = max((i for i, m in enumerate(messages) if m.role == "assistant"), default=0)
    results = [i for i, m in enumerate(messages) if m.role == "tool"]
    calls: list[ToolCall] = []
    for i, m in enumerate(messages[:newest]):
        if m.role == "assistant":
            calls = m.tool_calls  # ids are unique within one reply only
        if m.role != "tool" or m.content.startswith('{"error"'):  # why it failed: short
            continue
        if total <= limit * 3 // 4:
            return gone
        call = next((c for c in calls if c.id == m.tool_call_id), None)
        again = call is not None and call.name in reads
        stub = replace(m, content=STUB if again else STUB_DONE, images=[])
        if (saved := size(m) - size(stub)) > 0:
            messages[i] = stub
            total -= saved
            if call is not None and again:
                gone.append(call)
    # shortcut: long arguments of earlier calls stay; stub them too if a turn that draws
    # many artifacts runs out of room.
    if total <= limit or not (last := [i for i in results if i > newest]):
        return gone
    others = total - sum(size(messages[i]) for i in last)
    share = max((limit - others) // len(last), 200)
    for i in last:
        m = messages[i]
        if size(m) > share:
            body, mark, note = m.content.partition(NOTE)
            text = share - PICTURE * len(m.images) - tokens(CUT + mark + note)
            messages[i] = replace(m, content=clip(body, max(text, 200)) + CUT + mark + note)
    return gone
