"""In-app MLX models (local_mlx.py) with a fake MLX backend and a fake Hugging Face:
no weights are downloaded and `mlx` is never imported."""

import asyncio
import hashlib
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest

from argos import agents, caldav_sync, classifier, local_mlx, summarizer
from argos.classifier import ClassifierError, ClassifyContext, MlxClassifier
from argos.config import Settings
from argos.hub import hub
from argos.local_mlx import MLX_MODELS, MlxDownloads, MlxError, MlxRuntime
from argos.models import Agent, AgentBackend

KEY = "qwen3.5-2b"
WEIGHTS = b"\x00" * 3000


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> None:
    """An Apple Silicon Mac with mlx-lm and mlx-vlm installed."""
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: True)
    monkeypatch.setattr(local_mlx, "_installed", everything)


def everything(module: str) -> bool:
    return True


def only_mlx_lm(module: str) -> bool:
    return module == "mlx_lm"


@pytest.fixture
def config(settings: Settings) -> Settings:
    return settings.model_copy(update={"mlx_idle_unload": 60.0})


def downloaded(config: Settings, key: str = KEY) -> Path:
    """A verified download as MlxDownloads leaves it: files plus the manifest."""
    path = local_mlx.model_dir(config, key)
    path.mkdir(parents=True)
    (path / "config.json").write_text("{}")
    (path / "model.safetensors").write_bytes(WEIGHTS)
    files = [
        {"name": "config.json", "size": 2, "sha256": None},
        {
            "name": "model.safetensors",
            "size": len(WEIGHTS),
            "sha256": hashlib.sha256(WEIGHTS).hexdigest(),
        },
    ]
    revision = MLX_MODELS[key].revision
    (path / local_mlx.MANIFEST).write_text(json.dumps({"revision": revision, "files": files}))
    return path


class FakeBackend:
    def __init__(self, replies: list[str] | None = None, delay: float = 0.0) -> None:
        self.replies = replies or ['{"type": "idea", "title": "x", "confidence": 0.9}']
        self.delay = delay
        self.loads: list[tuple[str, str]] = []
        self.unloads: list[Any] = []
        self.prompts: list[Any] = []
        self.running = 0
        self.overlap = False
        self.stopped: list[bool] = []
        self.tools: list[Any] = []
        self.samples: list[bool] = []  # chat samples; classification is greedy
        self.piece = 4  # characters per streamed piece
        self.piece_delay = 0.0
        self.scores: list[dict[str, float]] = []  # choose(): one per call
        self.choices: list[Any] = []

    def load(self, path: Path, engine: str) -> Any:
        self.loads.append((path.name, engine))
        return ("handle", path.name)

    def generate(
        self,
        handle: Any,
        messages: Any,
        max_tokens: int,
        stop: threading.Event,
        on_text: Any = None,
        tools: Any = None,
        sample: bool = False,
    ) -> str:
        self.samples.append(sample)
        self.running += 1
        self.overlap |= self.running > 1
        try:
            self.prompts.append((handle, messages, max_tokens))
            self.tools.append(tools)
            end = time.monotonic() + self.delay
            while time.monotonic() < end and not stop.is_set():
                time.sleep(0.005)
            reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
            if on_text is not None:  # streamed in a few pieces
                for start in range(0, len(reply), self.piece):
                    if stop.is_set():
                        break
                    on_text(reply[start : start + self.piece])
                    time.sleep(self.piece_delay)
            self.stopped.append(stop.is_set())
            return reply
        finally:
            self.running -= 1

    def choose(self, handle: Any, messages: Any, labels: list[str]) -> dict[str, float]:
        self.choices.append((handle, messages, labels))
        scores = self.scores.pop(0) if self.scores else {}
        return {label: scores.get(label, 0.0) for label in labels}

    def unload(self, handle: Any) -> None:
        self.unloads.append(handle)


MESSAGES = [{"role": "user", "content": "hi"}]


def loaded(runtime: MlxRuntime) -> bool:
    """Read anew each time (pyright narrows a repeated property read)."""
    return runtime.loaded is not None


# --- catalog and platform -------------------------------------------------------------------


def test_catalog_pins_both_models() -> None:
    assert set(MLX_MODELS) == {"lfm3-1.7b", "qwen3.5-2b", "tev1-0.8b", "tev1-4b"}
    assert [k for k, m in MLX_MODELS.items() if m.decision] == ["tev1-0.8b", "tev1-4b"]
    assert MLX_MODELS["lfm3-1.7b"].repo == "LiquidAI/LFM3-1.7B-MLX-4bit"
    assert MLX_MODELS["qwen3.5-2b"].repo == "mlx-community/Qwen3.5-2B-4bit"
    assert all(len(m.revision) == 40 for m in MLX_MODELS.values())  # commits, not "main"


def test_mlx_is_never_imported_at_module_level() -> None:
    source = Path(local_mlx.__file__).read_text()
    assert "\nimport mlx" not in source and "\nfrom mlx" not in source


def test_unsupported_reasons(monkeypatch: pytest.MonkeyPatch) -> None:
    lfm3, qwen = MLX_MODELS["lfm3-1.7b"], MLX_MODELS["qwen3.5-2b"]
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: False)
    assert "Apple Silicon" in (local_mlx.unsupported_reason(qwen) or "")
    assert not local_mlx.available()
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: True)
    monkeypatch.setattr(local_mlx, "_installed", only_mlx_lm)
    assert local_mlx.unsupported_reason(qwen) is None
    assert "mlx-vlm" in (local_mlx.unsupported_reason(lfm3, "en") or "")  # LFM3 needs it
    monkeypatch.setattr(local_mlx, "_installed", everything)
    assert local_mlx.unsupported_reason(lfm3) is None


# --- runtime -------------------------------------------------------------------------------


async def test_loads_lazily_and_keeps_one_model(config: Settings, mac: None) -> None:
    downloaded(config, "qwen3.5-2b")
    downloaded(config, "lfm3-1.7b")
    backend = FakeBackend(["a", "b", "c"])
    runtime = MlxRuntime(lambda: config, backend)
    assert backend.loads == [] and runtime.loaded is None  # nothing until asked
    assert await runtime.generate(KEY, MESSAGES, max_tokens=10) == "a"
    assert await runtime.generate(KEY, MESSAGES, max_tokens=10) == "b"
    assert backend.loads == [(KEY, "mlx_lm")]  # loaded once
    await runtime.generate("lfm3-1.7b", MESSAGES, max_tokens=10)
    assert backend.loads[-1] == ("lfm3-1.7b", "mlx_vlm")
    assert backend.unloads == [("handle", KEY)]  # the other one left memory first
    assert runtime.loaded == "lfm3-1.7b"
    await runtime.stop()
    assert runtime.loaded is None and len(backend.unloads) == 2


async def test_one_generation_at_a_time(config: Settings, mac: None) -> None:
    downloaded(config)
    backend = FakeBackend(delay=0.05)
    runtime = MlxRuntime(lambda: config, backend)
    await asyncio.gather(*(runtime.generate(KEY, MESSAGES, max_tokens=5) for _ in range(4)))
    assert len(backend.prompts) == 4 and not backend.overlap
    await runtime.stop()


async def test_idle_model_is_unloaded(settings: Settings, mac: None) -> None:
    config = settings.model_copy(update={"mlx_idle_unload": 0.05})
    downloaded(config)
    backend = FakeBackend()
    runtime = MlxRuntime(lambda: config, backend)
    await runtime.generate(KEY, MESSAGES, max_tokens=5)
    assert runtime.loaded == KEY
    for _ in range(100):
        if not loaded(runtime) and backend.unloads:
            break
        await asyncio.sleep(0.01)
    assert not loaded(runtime) and backend.unloads == [("handle", KEY)]
    await runtime.generate(KEY, MESSAGES, max_tokens=5)  # loads again when needed
    assert len(backend.loads) == 2
    await runtime.stop()


async def test_a_cancelled_request_stops_generating_and_keeps_the_lock(
    config: Settings, mac: None
) -> None:
    """A caller's timeout stops the generation at the next token; the next request
    waits for the thread to let go of the model instead of running beside it."""
    downloaded(config)
    backend = FakeBackend(delay=5)
    runtime = MlxRuntime(lambda: config, backend)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.1):
            await runtime.generate(KEY, MESSAGES, max_tokens=5)
    assert backend.stopped == [True] and backend.running == 0
    backend.delay = 0
    await runtime.generate(KEY, MESSAGES, max_tokens=5)
    assert not backend.overlap
    await runtime.stop()


async def test_refuses_unknown_missing_or_unsupported_models(
    config: Settings, monkeypatch: pytest.MonkeyPatch, mac: None
) -> None:
    runtime = MlxRuntime(lambda: config, FakeBackend())
    with pytest.raises(MlxError, match="unknown"):
        await runtime.generate("gpt-9", MESSAGES, max_tokens=5)
    with pytest.raises(MlxError, match="not downloaded"):
        await runtime.generate(KEY, MESSAGES, max_tokens=5)
    downloaded(config)
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: False)
    with pytest.raises(MlxError, match="Apple Silicon"):
        await runtime.generate(KEY, MESSAGES, max_tokens=5)
    await runtime.stop()
    with pytest.raises(MlxError, match="shutting down"):
        await runtime.generate(KEY, MESSAGES, max_tokens=5)


# --- downloads ------------------------------------------------------------------------------


class FakeHub:
    """Hugging Face's file list and file downloads for one model."""

    def __init__(self, weights: bytes = WEIGHTS, published: bytes | None = None) -> None:
        self.files = {
            "config.json": b'{"model_type": "qwen3_5"}',
            "model.safetensors": weights,
            "tokenizer.json": b"{}",
            "README.md": b"# readme",
            "modeling_x.py": b"import os",
            "../escape.json": b"{}",
        }
        self.sha = hashlib.sha256(published if published is not None else weights).hexdigest()
        self.gate: asyncio.Event | None = None
        self.requests: list[str] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(path)
        model = MLX_MODELS[KEY]
        if path == f"/api/models/{model.repo}/revision/{model.revision}":
            siblings = [
                {"rfilename": name, "size": len(data)}
                | ({"lfs": {"sha256": self.sha}} if name.endswith(".safetensors") else {})
                for name, data in self.files.items()
            ]
            return httpx.Response(200, json={"siblings": siblings})
        prefix = f"/{model.repo}/resolve/{model.revision}/"
        name = path.removeprefix(prefix)
        if name == "model.safetensors" and self.gate is not None:
            await self.gate.wait()
        return httpx.Response(200, content=self.files[name])


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    async def publish(type_: str, data: dict[str, Any]) -> None:
        if data.get("object_type") == "mlx_model":
            seen.append(data["object"])

    monkeypatch.setattr(hub, "publish", publish)
    yield seen


def downloads(config: Settings, fake: FakeHub) -> MlxDownloads:
    return MlxDownloads(
        lambda: config, MlxRuntime(lambda: config, FakeBackend()), httpx.MockTransport(fake.handle)
    )


async def test_download_keeps_only_model_files_and_lands_atomically(
    config: Settings, mac: None, events: list[dict[str, Any]]
) -> None:
    fake = FakeHub()
    jobs = downloads(config, fake)
    assert jobs.status(KEY).state == "absent"
    assert jobs.start(KEY).state == "downloading"
    await jobs.wait(KEY)
    target = local_mlx.model_dir(config, KEY)
    assert sorted(p.name for p in target.iterdir()) == [
        local_mlx.MANIFEST,
        "config.json",
        "model.safetensors",
        "tokenizer.json",
    ]  # no README, no code, nothing outside the folder
    manifest = json.loads((target / local_mlx.MANIFEST).read_text())
    assert manifest["revision"] == MLX_MODELS[KEY].revision
    assert {f["name"]: f["sha256"] for f in manifest["files"]}["model.safetensors"] == (
        hashlib.sha256(WEIGHTS).hexdigest()
    )
    assert not (config.mlx_models_dir / f".partial-{KEY}").exists()
    assert not (config.mlx_models_dir / "escape.json").exists()
    assert jobs.status(KEY).state == "ready" and local_mlx.is_downloaded(config, KEY)
    assert events[-1]["state"] == "ready"
    assert all("resolve" not in r or "README" not in r for r in fake.requests)


async def test_a_corrupt_download_never_becomes_the_model(
    config: Settings, mac: None, events: list[dict[str, Any]]
) -> None:
    jobs = downloads(config, FakeHub(published=b"something else"))
    jobs.start(KEY)
    await jobs.wait(KEY)
    state = jobs.status(KEY)
    assert state.state == "failed" and "checksum" in (state.error or "")
    assert not local_mlx.is_downloaded(config, KEY)
    assert events[-1]["state"] == "failed"


async def test_cancel_stops_and_cleans_up(
    config: Settings, mac: None, events: list[dict[str, Any]]
) -> None:
    fake = FakeHub()
    fake.gate = asyncio.Event()  # the weights never arrive
    jobs = downloads(config, fake)
    jobs.start(KEY)
    for _ in range(100):
        if any(r.endswith("model.safetensors") for r in fake.requests):
            break
        await asyncio.sleep(0.01)
    state = await jobs.cancel(KEY)
    assert state.state == "absent"
    assert not (config.mlx_models_dir / f".partial-{KEY}").exists()
    assert not local_mlx.is_downloaded(config, KEY)


async def test_delete_unloads_and_removes_the_files(config: Settings, mac: None) -> None:
    downloaded(config)
    backend = FakeBackend()
    runtime = MlxRuntime(lambda: config, backend)
    jobs = MlxDownloads(lambda: config, runtime, httpx.MockTransport(FakeHub().handle))
    await runtime.generate(KEY, MESSAGES, max_tokens=5)
    assert (await jobs.delete(KEY)).state == "absent"
    assert runtime.loaded is None and backend.unloads
    assert not local_mlx.model_dir(config, KEY).exists()
    await runtime.stop()


async def test_no_download_without_room_or_support(
    config: Settings, monkeypatch: pytest.MonkeyPatch, mac: None
) -> None:
    jobs = downloads(config, FakeHub())

    def full(path: Path) -> Any:
        return type("Usage", (), {"free": 10})()

    monkeypatch.setattr(local_mlx.shutil, "disk_usage", full)
    with pytest.raises(MlxError, match="디스크"):
        jobs.start(KEY)
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: False)
    with pytest.raises(MlxError, match="Apple Silicon"):
        jobs.start(KEY)


# --- classifier, summarizer and privacy -----------------------------------------------------


class FakeRuntime:
    def __init__(self, replies: list[str] | Exception) -> None:
        self.replies = replies
        self.asked: list[Any] = []

    async def generate(self, key: str, messages: Any, *, max_tokens: int) -> str:
        self.asked.append(messages)
        if isinstance(self.replies, Exception):
            raise self.replies
        return self.replies.pop(0)


def context(config: Settings) -> ClassifyContext:
    from datetime import UTC, datetime

    return ClassifyContext(
        now=datetime(2026, 12, 1, tzinfo=UTC),
        tz=config.zoneinfo,
        channel_name=None,
        channel_kind=None,
        channel_names=["알고리즘"],
    )


async def test_mlx_classifier_reads_json_and_asks_again_once(config: Settings) -> None:
    good = json.dumps({"type": "task", "title": "과제 제출", "channel_hint": "알고리즘"})
    runtime: Any = FakeRuntime(["Sure! here it is", f"```json\n{good}\n```"])
    got = await MlxClassifier(runtime, KEY).classify("알고리즘 과제 제출", context(config))
    assert (got.type, got.title, got.channel_hint) == ("task", "과제 제출", "알고리즘")
    assert got.confidence == 0.5  # not given: low, never auto-applied
    assert "JSON" in runtime.asked[0][0]["content"]  # the prompt asks for the object
    assert runtime.asked[1][-2] == {"role": "assistant", "content": "Sure! here it is"}

    hopeless: Any = FakeRuntime(["no", "still no"])
    with pytest.raises(ClassifierError, match="unusable"):
        await MlxClassifier(hopeless, KEY).classify("x", context(config))
    broken: Any = FakeRuntime(MlxError("not downloaded"))
    with pytest.raises(ClassifierError, match="not downloaded"):
        await MlxClassifier(broken, KEY).classify("x", context(config))


async def test_mlx_summary_and_text_model(config: Settings) -> None:
    runtime: Any = FakeRuntime(["- 3장까지\n- 101호"])
    summary = await summarizer.TextSummarizer(summarizer.MlxText(runtime, KEY)).summarize(
        "중간고사", "범위 3장, 장소 101호", "ko"
    )
    assert summary == "- 3장까지\n- 101호"


def test_builders_pick_mlx_only_when_the_model_is_here(config: Settings, mac: None) -> None:
    runtime = MlxRuntime(lambda: config, FakeBackend())
    mlx = config.model_copy(update={"classifier_provider": "mlx", "classifier_model": KEY})
    assert classifier.build_classifier(mlx, runtime) is None  # not downloaded yet
    assert summarizer.build_summarizer(mlx, runtime) is None
    downloaded(config)
    assert isinstance(classifier.build_classifier(mlx, runtime), MlxClassifier)
    assert isinstance(summarizer.build_summarizer(mlx, runtime), summarizer.TextSummarizer)
    assert isinstance(summarizer.build_text_model(mlx, runtime), summarizer.MlxText)
    assert classifier.build_classifier(mlx, None) is None  # no runtime: nothing to run on
    assert summarizer.classifier_chat(mlx) is None  # no OpenAI endpoint behind it


def test_notes_and_agents_with_an_mlx_classifier(config: Settings) -> None:
    mlx = config.model_copy(update={"classifier_provider": "mlx", "classifier_model": KEY})
    assert asyncio.run(caldav_sync.notes_stay_local(mlx))  # runs inside Argos
    # The built-in local agent must not send the catalog key to Ollama as a model name.
    builtin = Agent(name="local", backend=AgentBackend.OLLAMA, is_builtin=True)
    with pytest.raises(agents.AgentUnavailable):
        agents.local_target(builtin, mlx)


# --- review fixes: verified weights, file changes under the runtime lock, shutdown ----------


def test_only_verified_weights_count_as_downloaded(config: Settings) -> None:
    path = local_mlx.model_dir(config, KEY)
    path.mkdir(parents=True)
    (path / "config.json").write_text("{}")
    assert not local_mlx.is_downloaded(config, KEY)  # a config alone is no model
    downloaded_path = downloaded(config, "lfm3-1.7b")
    assert local_mlx.is_downloaded(config, "lfm3-1.7b")
    weights = downloaded_path / "model.safetensors"
    weights.write_bytes(WEIGHTS[:10])  # cut short after it was verified
    assert not local_mlx.is_downloaded(config, "lfm3-1.7b")
    weights.unlink()
    assert not local_mlx.is_downloaded(config, "lfm3-1.7b")
    weights.write_bytes(WEIGHTS)
    manifest = downloaded_path / local_mlx.MANIFEST
    data = json.loads(manifest.read_text())
    manifest.write_text(json.dumps(data | {"revision": "main"}))  # another revision
    assert not local_mlx.is_downloaded(config, "lfm3-1.7b")
    unchecked = [f | {"sha256": None} for f in data["files"]]
    manifest.write_text(json.dumps(data | {"files": unchecked}))  # weights never checked
    assert not local_mlx.is_downloaded(config, "lfm3-1.7b")
    manifest.write_text("{not json")
    assert not local_mlx.is_downloaded(config, "lfm3-1.7b")


class UncheckedHub(FakeHub):
    """Weights without a published SHA-256, or no weights at all."""

    def __init__(self, weights: bool = True) -> None:
        super().__init__()
        if not weights:
            del self.files["model.safetensors"]

    async def handle(self, request: httpx.Request) -> httpx.Response:
        response = await super().handle(request)
        if "/api/models/" in request.url.path:
            siblings = [
                {k: v for k, v in s.items() if k != "lfs"} for s in response.json()["siblings"]
            ]
            return httpx.Response(200, json={"siblings": siblings})
        return response


@pytest.mark.parametrize(
    ("fake", "error"), [(UncheckedHub(), "checksum"), (UncheckedHub(weights=False), "weights")]
)
async def test_weights_must_be_checksummed(
    config: Settings, mac: None, fake: FakeHub, error: str
) -> None:
    jobs = downloads(config, fake)
    jobs.start(KEY)
    await jobs.wait(KEY)
    state = jobs.status(KEY)
    assert state.state == "failed" and error in (state.error or "")
    assert not local_mlx.model_dir(config, KEY).exists()


async def test_delete_waits_for_a_running_generation_and_unloads(
    config: Settings, mac: None
) -> None:
    """Deleting while the model answers: the files go only after the answer, the model
    leaves memory, and a request queued behind the delete finds no model to load."""
    path = downloaded(config)
    seen: list[bool] = []

    class Watching(FakeBackend):
        def generate(
            self,
            handle: Any,
            messages: Any,
            max_tokens: int,
            stop: threading.Event,
            on_text: Any = None,
            tools: Any = None,
            sample: bool = False,
        ) -> str:
            reply = super().generate(handle, messages, max_tokens, stop, on_text, tools, sample)
            seen.append(path.exists())  # the files were still there while it ran
            return reply

    backend = Watching(delay=0.2)
    runtime = MlxRuntime(lambda: config, backend)
    jobs = MlxDownloads(lambda: config, runtime, httpx.MockTransport(FakeHub().handle))
    first = asyncio.create_task(runtime.generate(KEY, MESSAGES, max_tokens=5))
    for _ in range(200):
        if backend.prompts:
            break
        await asyncio.sleep(0.005)
    gone = asyncio.create_task(jobs.delete(KEY))
    await asyncio.sleep(0.05)  # the delete waits on the runtime's lock
    later = asyncio.create_task(runtime.generate(KEY, MESSAGES, max_tokens=5))
    assert await first
    assert (await gone).state == "absent"
    with pytest.raises(MlxError, match="not downloaded"):
        await later
    assert seen == [True] and not path.exists()
    assert runtime.loaded is None and backend.unloads == [("handle", KEY)]
    assert len(backend.loads) == 1  # never loaded from deleted files
    await runtime.stop()


async def test_stop_during_load_never_starts_generating(
    config: Settings, mac: None, events: list[dict[str, Any]]
) -> None:
    downloaded(config)
    gate = threading.Event()

    class SlowLoad(FakeBackend):
        def load(self, path: Path, engine: str) -> Any:
            gate.wait(5)
            return super().load(path, engine)

    backend = SlowLoad()
    runtime = MlxRuntime(lambda: config, backend)
    request = asyncio.create_task(runtime.generate(KEY, MESSAGES, max_tokens=5))
    await asyncio.sleep(0.05)  # loading
    stopping = asyncio.create_task(runtime.stop())
    await asyncio.sleep(0.01)
    gate.set()
    with pytest.raises(MlxError, match="shutting down"):
        await request
    await stopping
    assert backend.prompts == []  # no generation after shutdown began
    assert backend.unloads == [("handle", KEY)] and runtime.loaded is None
    assert [e.get("loaded") for e in events] == [True, False]


async def test_loading_and_unloading_are_announced(
    config: Settings, mac: None, events: list[dict[str, Any]]
) -> None:
    downloaded(config)
    runtime = MlxRuntime(lambda: config, FakeBackend())
    await runtime.generate(KEY, MESSAGES, max_tokens=5)
    await runtime.generate(KEY, MESSAGES, max_tokens=5)
    assert events == [{"key": KEY, "loaded": True}]  # once, not per request
    await runtime.stop()
    assert events[-1] == {"key": KEY, "loaded": False}


# --- review fixes: only listed files installed, folder work outlives a cancellation --------


async def test_stale_shards_in_a_reused_partial_folder_are_not_installed(
    config: Settings, mac: None
) -> None:
    partial = config.mlx_models_dir / f".partial-{KEY}"
    partial.mkdir(parents=True)
    (partial / "model-00002-of-00002.safetensors").write_bytes(b"old shard")  # earlier attempt
    (partial / "model.safetensors.index.json").write_text("{}")
    (partial / "nested").mkdir()
    (partial / "nested" / "extra.json").write_text("{}")
    jobs = downloads(config, FakeHub())
    jobs.start(KEY)
    await jobs.wait(KEY)
    target = local_mlx.model_dir(config, KEY)
    assert sorted(p.name for p in target.iterdir()) == [
        local_mlx.MANIFEST,
        "config.json",
        "model.safetensors",
        "tokenizer.json",
    ]
    assert jobs.status(KEY).state == "ready"
    assert not partial.exists() and not (config.mlx_models_dir / f".staging-{KEY}").exists()


async def wait_for(flag: threading.Event) -> None:
    for _ in range(400):
        if flag.is_set():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("never started")


async def test_cancelling_an_install_waits_for_the_folder_work(
    config: Settings, mac: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancelled while the model folder is being replaced: the job and the runtime lock
    stay held until that thread is done, so a retry never races an old install."""
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    install = local_mlx._install  # pyright: ignore[reportPrivateUsage]

    def slow_install(staging: Path, target: Path) -> None:
        started.set()
        release.wait(5)
        install(staging, target)
        finished.set()

    monkeypatch.setattr(local_mlx, "_install", slow_install)
    runtime = MlxRuntime(lambda: config, FakeBackend())
    jobs = MlxDownloads(lambda: config, runtime, httpx.MockTransport(FakeHub().handle))
    jobs.start(KEY)
    await wait_for(started)
    cancelling = asyncio.create_task(jobs.cancel(KEY))
    await asyncio.sleep(0.05)
    assert not cancelling.done()
    assert runtime._lock.locked()  # pyright: ignore[reportPrivateUsage]
    assert jobs.start(KEY).state == "downloading"  # still this job's: no second one
    assert KEY in jobs._tasks  # pyright: ignore[reportPrivateUsage]
    release.set()
    await cancelling
    assert finished.is_set() and not runtime._lock.locked()  # pyright: ignore[reportPrivateUsage]
    assert jobs._tasks == {}  # pyright: ignore[reportPrivateUsage]
    # The install had already begun replacing the folder and was allowed to finish.
    assert jobs.status(KEY).state == "ready" and local_mlx.is_downloaded(config, KEY)
    jobs.start(KEY)  # nothing to do: no old thread left to touch the folder
    await jobs.wait(KEY)
    assert local_mlx.is_downloaded(config, KEY)


async def test_cancelling_a_delete_keeps_the_lock_until_the_files_are_gone(
    config: Settings, mac: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = downloaded(config)
    started, release = threading.Event(), threading.Event()
    rmtree = local_mlx.shutil.rmtree

    def slow_rmtree(target: Any, ignore_errors: bool = False) -> None:
        if Path(target) == path:
            started.set()
            release.wait(5)
        rmtree(target, ignore_errors)

    monkeypatch.setattr(local_mlx.shutil, "rmtree", slow_rmtree)
    backend = FakeBackend()
    runtime = MlxRuntime(lambda: config, backend)
    jobs = MlxDownloads(lambda: config, runtime, httpx.MockTransport(FakeHub().handle))
    deleting = asyncio.create_task(jobs.delete(KEY))
    await wait_for(started)
    deleting.cancel()
    request = asyncio.create_task(runtime.generate(KEY, MESSAGES, max_tokens=5))
    await asyncio.sleep(0.05)
    assert not deleting.done() and not request.done()  # both wait for the thread
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await deleting
    with pytest.raises(MlxError, match="not downloaded"):
        await request  # ran only after the folder was gone
    assert not path.exists() and backend.loads == []
    await runtime.stop()


async def test_a_retry_during_cancel_cleanup_waits_for_it(
    config: Settings, mac: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel shows "absent" while it still removes the shared partial and staging
    folders; a retry started then must not stage into folders that cleanup removes."""
    jobs = downloads(config, FakeHub(published=b"something else"))
    jobs.start(KEY)
    await jobs.wait(KEY)  # failed: the partial folder stays for the next attempt
    partial = config.mlx_models_dir / f".partial-{KEY}"
    assert jobs.status(KEY).state == "failed" and partial.exists()

    started, release = threading.Event(), threading.Event()
    rmtree = local_mlx.shutil.rmtree

    def slow_rmtree(target: Any, ignore_errors: bool = False) -> None:
        if Path(target) == partial:
            started.set()
            release.wait(5)
        rmtree(target, ignore_errors)

    monkeypatch.setattr(local_mlx.shutil, "rmtree", slow_rmtree)
    good = FakeHub()
    jobs._transport = httpx.MockTransport(good.handle)  # pyright: ignore[reportPrivateUsage]
    cancelling = asyncio.create_task(jobs.cancel(KEY))
    await wait_for(started)
    assert jobs.status(KEY).state == "absent"
    assert jobs.start(KEY).state == "downloading"  # the retry is taken...
    await asyncio.sleep(0.05)
    assert good.requests == []  # ...but waits for the old folders to go
    release.set()
    assert (await cancelling).state == "downloading"  # the retry's, not reset by cancel
    await jobs.wait(KEY)
    state = jobs.status(KEY)
    assert state.state == "ready" and state.error is None, state
    assert local_mlx.is_downloaded(config, KEY)
    assert not partial.exists() and not (config.mlx_models_dir / f".staging-{KEY}").exists()


# --- review fixes: the macOS MLX was built for, one tool prompt for both engines -------------


class FakeDistribution:
    def __init__(self, wheel: str) -> None:
        self.wheel = wheel

    def read_text(self, name: str) -> str | None:
        return self.wheel if name == "WHEEL" else None


@pytest.fixture
def mlx_wheels(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    """MLX wheels as installed (their WHEEL files), by distribution name."""
    wheels: dict[str, str] = {}

    def distribution(name: str) -> FakeDistribution:
        if name not in wheels:
            raise local_mlx.importlib.metadata.PackageNotFoundError(name)
        return FakeDistribution(wheels[name])

    monkeypatch.setattr(local_mlx.importlib.metadata, "distribution", distribution)
    local_mlx.mlx_minimum_macos.cache_clear()
    yield wheels
    local_mlx.mlx_minimum_macos.cache_clear()


def test_mlx_minimum_macos_comes_from_the_wheel_tags(mlx_wheels: dict[str, str]) -> None:
    assert local_mlx.mlx_minimum_macos() is None  # not installed
    local_mlx.mlx_minimum_macos.cache_clear()
    mlx_wheels["mlx"] = "Wheel-Version: 1.0\nTag: cp313-cp313-macosx_14_0_arm64\n"
    # The oldest of one wheel's tags; the newest across the wheels.
    mlx_wheels["mlx-metal"] = "Tag: py3-none-macosx_15_0_arm64\nTag: py3-none-macosx_26_0_arm64\n"
    assert local_mlx.mlx_minimum_macos() == (15, 0)


def test_an_older_macos_reports_mlx_unavailable(
    monkeypatch: pytest.MonkeyPatch, mlx_wheels: dict[str, str]
) -> None:
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: True)
    monkeypatch.setattr(local_mlx, "_installed", everything)
    mlx_wheels["mlx"] = "Tag: cp313-cp313-macosx_27_0_arm64\n"
    qwen = MLX_MODELS["qwen3.5-2b"]
    monkeypatch.setattr(local_mlx.platform, "mac_ver", lambda: ("26.4.1", ("", "", ""), "arm64"))
    assert local_mlx.macos_too_old() == (27, 0)
    assert not local_mlx.available()
    assert local_mlx.unsupported_reason(qwen) == "이 빌드의 MLX는 macOS 27.0 이상에서만 돌아요."
    assert "macOS 27.0 or later" in (local_mlx.unsupported_reason(qwen, "en") or "")
    monkeypatch.setattr(local_mlx.platform, "mac_ver", lambda: ("27.2", ("", "", ""), "arm64"))
    assert local_mlx.macos_too_old() is None
    assert local_mlx.available() and local_mlx.unsupported_reason(qwen) is None
    monkeypatch.setattr(local_mlx.platform, "mac_ver", lambda: ("", ("", "", ""), ""))
    assert local_mlx.macos_too_old() is None  # not a Mac: platform_ready decides


async def test_the_runtime_refuses_mlx_on_an_older_macos(
    settings: Settings, mac: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    downloaded(settings, KEY)
    backend = FakeBackend()
    runtime = MlxRuntime(lambda: settings, backend)
    monkeypatch.setattr(local_mlx, "macos_too_old", lambda: (27, 0))
    with pytest.raises(MlxError, match=r"macOS 27\.0"):
        await runtime.generate(KEY, MESSAGES, max_tokens=5)
    assert backend.loads == []  # nothing was loaded
    await runtime.stop()


def test_mlx_that_cannot_load_is_an_mlx_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(name: str) -> Any:
        raise ImportError("Symbol not found: _MTLResidencySetDescriptor")

    monkeypatch.setattr(local_mlx, "_module", broken)
    with pytest.raises(MlxError, match="could not start"):
        local_mlx.MlxBackend().load(Path("model"), "mlx_lm")


class FakeTemplates:
    """mlx-lm's tokenizer and mlx-vlm's module: both record the template arguments."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def apply_chat_template(self, *args: Any, **kwargs: Any) -> str:
        self.calls.append(("vlm" if len(args) == 3 else "lm", kwargs))
        return "prompt"


def test_both_engines_get_the_tool_schemas() -> None:
    tools = [{"type": "function", "function": {"name": "list_tasks"}}]
    lm, vlm = FakeTemplates(), FakeTemplates()
    model = type("Model", (), {"config": {}})()
    assert local_mlx.chat_prompt(None, "mlx_lm", model, lm, MESSAGES, tools) == "prompt"
    assert local_mlx.chat_prompt(vlm, "mlx_vlm", model, None, MESSAGES, tools) == "prompt"
    (_, lm_args), (_, vlm_args) = lm.calls[0], vlm.calls[0]
    assert lm_args["tools"] == vlm_args["tools"] == tools
    assert lm_args["enable_thinking"] is vlm_args["enable_thinking"] is False
    assert vlm_args["num_images"] == 0
    local_mlx.chat_prompt(vlm, "mlx_vlm", model, None, MESSAGES, None)
    assert vlm.calls[1][1]["tools"] is None  # no tools: the template writes none
