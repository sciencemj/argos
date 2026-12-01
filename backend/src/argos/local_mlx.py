"""Small language models run inside Argos with Apple MLX: the inbox classifier, LMS
notice summaries and course digests without Ollama or any server.

`mlx` and `mlx_lm` are imported only inside the functions that use them: the server
starts (and the tests run) on Linux and on Macs without them, where `available()` is
False and the settings screen says so.

Catalog models either chat (inbox classifier with JSON, LMS summaries, chat and private
chat as the "이 Mac (MLX)" connection) or are decision models (Tev1): those only pick
one labelled option for the inbox classifier, scored in one forward pass.

- `MlxRuntime`: one model in memory at a time, one generation at a time (a lock), loaded
  on the first request and unloaded after `mlx_idle_unload` seconds without use, so the
  RAM and GPU memory go back to the rest of the Mac.
- `MlxDownloads`: fetches a catalog model's files from Hugging Face at a pinned revision
  into `mlx_models_dir/<key>` (a partial folder renamed when every file is complete and
  every weight file matches its published SHA-256), with progress over the hub. The
  folder counts as downloaded only with its manifest (`MANIFEST`), written last, listing
  checksummed `.safetensors` weights that are all still there at their verified size.
"""

import asyncio
import functools
import gc
import hashlib
import importlib.metadata
import importlib.util
import json
import logging
import os
import platform
import re
import shutil
import sys
import threading
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx2

from argos.config import Settings
from argos.hub import hub

log = logging.getLogger(__name__)

Engine = Literal["mlx_lm", "mlx_vlm"]


@dataclass(frozen=True)
class MlxModel:
    key: str
    label: str
    repo: str
    revision: str  # a commit: the files and hashes checked are exactly these
    size: int  # bytes of the files downloaded (for the disk check and progress)
    engine: Engine  # which MLX library loads it
    license: str
    # A decision model (Tev1): picks one labelled option, cannot chat or write.
    decision: bool = False

    @property
    def chat(self) -> bool:
        return not self.decision


# Sizes: the files `_wanted` keeps at the pinned revision (Hugging Face API, 2026-12-01).
MLX_MODELS: dict[str, MlxModel] = {
    m.key: m
    for m in (
        MlxModel(
            key="lfm3-1.7b",
            label="LFM3-1.7B",
            repo="LiquidAI/LFM3-1.7B-MLX-4bit",
            revision="91f34088d6946482cbcae11b85d4657093618c34",
            size=991_059_565,
            # No mlx-lm release reads LFM3 yet (ml-explore/mlx-lm#2016); the model card
            # names mlx-vlm >= 0.7.11, installed with the backend's `lfm3` extra.
            engine="mlx_vlm",
            license="LFM Open License",
        ),
        MlxModel(
            key="qwen3.5-2b",
            label="Qwen3.5-2B",
            repo="mlx-community/Qwen3.5-2B-4bit",
            revision="674aaa7240b91e8012fcad5d791b7dfe5ba90207",
            size=1_749_079_691,
            # mlx-lm >= 0.32 has `qwen3_5` and drops the vision tower when loading.
            engine="mlx_lm",
            license="Apache-2.0",
        ),
        # Together AI's Tev1 decision models (fine-tuned Qwen3.5) as plain 8-bit
        # `mlx_lm.convert` copies (conversion_metadata.json in each repo); Together has
        # published no MLX weights. 8-bit like Ollama's tev1 (Q8_0).
        MlxModel(
            key="tev1-0.8b",
            label="Tev1-0.8B",
            repo="SirSahOl/Tev1-0.8B-experimental-chat-mlx-8bit",
            revision="93f8a6f58c82fc7ee044ce8207f23adb6ff83c89",
            size=820_036_687,
            engine="mlx_lm",
            license="Experimental (base Qwen3.5: Apache-2.0)",
            decision=True,
        ),
        MlxModel(
            key="tev1-4b",
            label="Tev1-4B",
            repo="SirSahOl/Tev1-4B-experimental-chat-mlx-8bit",
            revision="79ff1476394114d756ad5aaa61cfe2de7c371525",
            size=4_489_716_896,
            engine="mlx_lm",
            license="Experimental (base Qwen3.5: Apache-2.0)",
            decision=True,
        ),
    )
}

# Files a model needs: weights, configs, tokenizer and chat template. Never code (some
# repos ship modeling_*.py for transformers' trust_remote_code), README or licences.
WANTED_SUFFIXES = (".safetensors", ".json", ".jinja", ".txt", ".model", ".tiktoken")
WEIGHTS_SUFFIX = ".safetensors"
# Written into the model folder after every file checked out: what was verified.
MANIFEST = "argos-manifest.json"


class MlxError(Exception):
    """Safe to show: a short reason, no paths or tracebacks."""


def platform_ready() -> bool:
    """An Apple Silicon Mac: the only place MLX runs."""
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


# MLX's compiled parts (mlx.core, libmlx, mlx.metallib) are built for one macOS release
# and later (their wheels' `macosx_<major>_<minor>` tag): on an older macOS they fail
# to load or crash on first use, so the version is checked before anything is imported.
MLX_DISTRIBUTIONS = ("mlx", "mlx-metal")


@functools.cache
def mlx_minimum_macos() -> tuple[int, int] | None:
    """The oldest macOS the installed MLX wheels were built for (from their WHEEL tags,
    which the desktop build copies along), or None when MLX is not installed."""
    needed: list[tuple[int, int]] = []
    for name in MLX_DISTRIBUTIONS:
        try:
            wheel = importlib.metadata.distribution(name).read_text("WHEEL") or ""
        except (importlib.metadata.PackageNotFoundError, OSError):
            continue
        tags = [(int(a), int(b)) for a, b in re.findall(r"macosx_(\d+)_(\d+)_", wheel)]
        if tags:
            needed.append(min(tags))
    return max(needed) if needed else None


def macos_version() -> tuple[int, int] | None:
    release = platform.mac_ver()[0]
    parts = [int(p) for p in release.split(".")[:2] if p.isdigit()]
    if not parts:
        return None
    return (parts[0], parts[1] if len(parts) > 1 else 0)


def macos_too_old() -> tuple[int, int] | None:
    """The macOS release MLX needs when this Mac runs an older one, else None."""
    needed, running = mlx_minimum_macos(), macos_version()
    if needed is None or running is None:
        return None
    return needed if running < needed else None


def engine_ready(engine: Engine) -> bool:
    return platform_ready() and macos_too_old() is None and _installed(engine)


def available() -> bool:
    """MLX can run here at all (mlx-lm installed on an Apple Silicon Mac)."""
    return engine_ready("mlx_lm")


def unsupported_reason(model: MlxModel, language: str = "ko") -> str | None:
    """Why this model cannot run in this build, or None."""
    if not platform_ready():
        return (
            "MLX runs only on Apple Silicon Macs."
            if language == "en"
            else "MLX는 Apple Silicon Mac에서만 돌아요."
        )
    if (needed := macos_too_old()) is not None:
        version = f"{needed[0]}.{needed[1]}"
        return (
            f"MLX in this build needs macOS {version} or later."
            if language == "en"
            else f"이 빌드의 MLX는 macOS {version} 이상에서만 돌아요."
        )
    if not engine_ready(model.engine):
        if model.engine == "mlx_vlm":
            return (
                f"{model.label} needs mlx-vlm, which this build does not include "
                "(uv sync --extra lfm3)."
                if language == "en"
                else f"{model.label}은 이 빌드에 없는 mlx-vlm이 있어야 돌아요 "
                "(uv sync --extra lfm3)."
            )
        return "mlx-lm is not installed." if language == "en" else "mlx-lm이 설치되지 않았어요."
    return None


def model_dir(settings: Settings, key: str) -> Path:
    if key not in MLX_MODELS:
        raise MlxError(f"unknown model: {key}")
    return settings.mlx_models_dir / key


def is_downloaded(settings: Settings, key: str) -> bool:
    """A complete, verified download: the manifest of the pinned revision names
    checksummed weights, and every file it lists is there at its verified size. (A
    folder with only a config, or with weights removed or cut short, is not.)"""
    model = MLX_MODELS.get(key)
    if model is None:
        return False
    folder = model_dir(settings, key)
    try:
        manifest: dict[str, Any] = json.loads((folder / MANIFEST).read_text())
        files: list[dict[str, Any]] = manifest["files"]
        if manifest.get("revision") != model.revision:
            return False
        names = {str(f["name"]) for f in files}
        if "config.json" not in names or not any(
            str(f["name"]).endswith(WEIGHTS_SUFFIX) and f.get("sha256") for f in files
        ):
            return False
        return all((folder / str(f["name"])).stat().st_size == int(f["size"]) for f in files)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def usable(settings: Settings, key: str) -> bool:
    """Downloaded and loadable in this build: the classifier may use it."""
    return is_downloaded(settings, key) and unsupported_reason(MLX_MODELS[key]) is None


def chats(key: str) -> bool:
    """A catalog model that writes text (not a decision model)."""
    model = MLX_MODELS.get(key)
    return model is not None and model.chat


def chat_models(settings: Settings) -> list[MlxModel]:
    """Downloaded models that can chat in this build: the "이 Mac (MLX)" connection."""
    return [m for m in MLX_MODELS.values() if m.chat and usable(settings, m.key)]


_runtime: "MlxRuntime | None" = None


def set_runtime(runtime: "MlxRuntime | None") -> None:
    """The app's runtime, for builders that only see Settings (agents.build_adapter)."""
    global _runtime
    _runtime = runtime


def runtime() -> "MlxRuntime | None":
    return _runtime


# --- running a model ---------------------------------------------------------------------


Messages = list[dict[str, Any]]
OnText = Callable[[str], None]


class Backend(Protocol):
    """What MlxRuntime needs from MLX; tests use a fake."""

    def load(self, path: Path, engine: Engine) -> Any: ...
    def generate(
        self,
        handle: Any,
        messages: Messages,
        max_tokens: int,
        stop: threading.Event,
        on_text: OnText | None = None,
        tools: list[dict[str, Any]] | None = None,
        sample: bool = False,
    ) -> str: ...
    def choose(self, handle: Any, messages: Messages, labels: list[str]) -> dict[str, float]: ...
    def unload(self, handle: Any) -> None: ...


def _module(name: str) -> Any:
    """Imported on first use only (see the module docstring)."""
    return importlib.import_module(name)


def template_options(tools: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Chat-template arguments both engines pass on to the model's template: the tool
    schemas (the template writes the tool prompt), and thinking off so thinking models
    (Qwen3.5) answer at once (templates without the switch ignore it)."""
    return {"tools": tools or None, "enable_thinking": False}


def chat_prompt(
    library: Any,
    engine: Engine,
    model: Any,
    tokenizer: Any,
    messages: Messages,
    tools: list[dict[str, Any]] | None,
) -> str:
    """The prompt text from the model's chat template, the same way for mlx-lm and
    mlx-vlm (whose `apply_chat_template` hands extra arguments to the template)."""
    options = template_options(tools)
    if engine == "mlx_vlm":
        return library.apply_chat_template(
            tokenizer, model.config, messages, add_generation_prompt=True, num_images=0, **options
        )
    return tokenizer.apply_chat_template(
        messages, add_generation_prompt=True, tokenize=False, **options
    )


class MlxBackend:
    """mlx-lm (and mlx-vlm for LFM3). Runs in worker threads, one call at a time."""

    def __init__(self, cache_limit_mb: int = 256) -> None:
        self._cache_limit = cache_limit_mb * 1024 * 1024

    def load(self, path: Path, engine: Engine) -> Any:
        try:
            mx = _module("mlx.core")
        except (ImportError, OSError) as exc:  # a library this macOS cannot load
            log.warning("mlx.core did not load: %s", exc)
            raise MlxError("MLX could not start on this Mac") from exc
        # Freed buffers beyond this go back to the system instead of MLX's cache.
        mx.set_cache_limit(self._cache_limit)
        model, tokenizer = _module(engine).load(str(path))
        return (engine, model, tokenizer)

    def generate(
        self,
        handle: Any,
        messages: Messages,
        max_tokens: int,
        stop: threading.Event,
        on_text: OnText | None = None,
        tools: list[dict[str, Any]] | None = None,
        sample: bool = False,
    ) -> str:
        engine, model, tokenizer = handle
        library = _module(engine)
        prompt = chat_prompt(library, engine, model, tokenizer, messages, tools)
        options: dict[str, Any] = {}
        if sample and engine == "mlx_lm":
            # Chat: Qwen3.5's suggested non-thinking sampling; greedy decoding of a small
            # model repeats itself. Classification and summaries stay greedy (stable).
            utils = _module("mlx_lm.sample_utils")
            options["sampler"] = utils.make_sampler(temp=0.7, top_p=0.8, top_k=20)
            options["logits_processors"] = utils.make_logits_processors(
                repetition_penalty=1.05, presence_penalty=1.5
            )
        parts: list[str] = []
        for response in library.stream_generate(
            model, tokenizer, prompt, max_tokens=max_tokens, **options
        ):
            text = str(response.text)
            parts.append(text)
            if on_text is not None and text:
                on_text(text)
            if stop.is_set():  # cancelled or shutting down: stop at the next token
                break
        return "".join(parts)

    def choose(self, handle: Any, messages: Messages, labels: list[str]) -> dict[str, float]:
        """A decision model's pick, like Ollama's /v1/systemone: one forward pass, and the
        probability of each option's label as the first answer token (renormalized over
        the labels, so nothing else can be chosen)."""
        engine, model, tokenizer = handle
        if engine != "mlx_lm":
            raise MlxError("decision models run on mlx-lm")
        mx = _module("mlx.core")
        ids = tokenizer.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=True, enable_thinking=False
        )
        label_ids: list[int] = []
        for label in labels:
            encoded = tokenizer.encode(label, add_special_tokens=False)
            if len(encoded) != 1:
                raise MlxError(f"option label {label!r} is not one token")
            label_ids.append(int(encoded[0]))
        logits = model(mx.array([ids]))[0, -1, :]
        picked = mx.softmax(logits[mx.array(label_ids)].astype(mx.float32), axis=-1)
        values = [float(v) for v in picked.tolist()]
        return dict(zip(labels, values, strict=True))

    def unload(self, handle: Any) -> None:
        del handle
        gc.collect()
        mx = _module("mlx.core")
        clear = getattr(mx, "clear_cache", None) or getattr(mx.metal, "clear_cache", None)
        if clear is not None:
            clear()


class MlxRuntime:
    """One model in memory at most; one generation at a time."""

    def __init__(self, settings: Callable[[], Settings], backend: Backend | None = None) -> None:
        self._settings = settings
        self.backend: Backend = backend or MlxBackend(settings().mlx_cache_limit_mb)
        self._lock = asyncio.Lock()
        self._key: str | None = None
        self._handle: Any = None
        self._last_used = 0.0
        self._idle: asyncio.Task[None] | None = None
        self._stop = threading.Event()  # tells a running generation to stop
        self._stopped = False

    @property
    def loaded(self) -> str | None:
        return self._key

    def _model(self, key: str, *, chat: bool | None = None) -> MlxModel:
        """Checks before waiting for the lock: known, runnable, the right kind."""
        if self._stopped:
            raise MlxError("MLX is shutting down")
        settings = self._settings()
        model = MLX_MODELS.get(key)
        if model is None:
            raise MlxError(f"unknown model: {key}")
        if (why := unsupported_reason(model, settings.language)) is not None:
            raise MlxError(why)
        if chat is True and not model.chat:
            raise MlxError(f"{model.label} only classifies (a decision model)")
        if chat is False and not model.decision:
            raise MlxError(f"{model.label} is not a decision model")
        return model

    async def _load(self, model: MlxModel) -> Any:
        """The model's handle, loaded if needed (inside the lock)."""
        if self._stopped:
            raise MlxError("MLX is shutting down")
        settings = self._settings()
        # Checked inside the lock: file changes (`files`) hold it too.
        if not is_downloaded(settings, model.key):
            raise MlxError(f"{model.label} is not downloaded")
        if self._key != model.key:
            await self._release()
            self._handle = await self._finish(
                asyncio.to_thread(self.backend.load, model_dir(settings, model.key), model.engine)
            )
            self._key = model.key
            await _announce_loaded(model.key, True)
            if self._stopped:  # shutdown began while it loaded: never start generating
                await self._release()
                raise MlxError("MLX is shutting down")
        return self._handle

    def _used(self) -> None:
        self._last_used = time.monotonic()
        self._schedule_unload()

    async def generate(self, key: str, messages: Messages, *, max_tokens: int) -> str:
        model = self._model(key, chat=True)  # decision models only answer `choose`
        async with self._lock:
            handle = await self._load(model)
            stop = threading.Event()
            self._stop = stop
            try:
                text: str = await self._finish(
                    asyncio.to_thread(self.backend.generate, handle, messages, max_tokens, stop),
                    stop,
                )
            finally:
                self._used()
        return text

    async def stream(
        self,
        key: str,
        messages: Messages,
        *,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncGenerator[str]:
        """The answer as it is written (chat). Leaving early (the run was cancelled, the
        reader went away) stops the generation, and the lock is held until the thread
        has let go of the model."""
        model = self._model(key, chat=True)
        async with self._lock:
            handle = await self._load(model)
            stop = threading.Event()
            self._stop = stop
            loop = asyncio.get_running_loop()
            pieces: asyncio.Queue[str | None] = asyncio.Queue()

            def on_text(text: str) -> None:
                loop.call_soon_threadsafe(pieces.put_nowait, text)

            work = asyncio.ensure_future(
                asyncio.to_thread(
                    self.backend.generate, handle, messages, max_tokens, stop, on_text, tools, True
                )
            )
            # Runs on the loop after every piece the thread queued before it returned.
            work.add_done_callback(lambda _: loop.call_soon(pieces.put_nowait, None))
            try:
                while (piece := await pieces.get()) is not None:
                    yield piece
                await work  # its error, if it failed
            finally:
                if not work.done():
                    stop.set()
                    await _settle(work)
                self._used()

    async def choose(self, key: str, messages: Messages, labels: list[str]) -> dict[str, float]:
        """A decision model's probability for each option label."""
        model = self._model(key, chat=False)
        async with self._lock:
            handle = await self._load(model)
            try:
                scores: dict[str, float] = await self._finish(
                    asyncio.to_thread(self.backend.choose, handle, messages, labels)
                )
            finally:
                self._used()
        return scores

    async def _finish(self, work: Awaitable[Any], stop: threading.Event | None = None) -> Any:
        """Awaits thread work; if the caller is cancelled (a timeout), the generation is
        told to stop and the lock is held until the thread is done with the model, so
        the next request never runs beside it."""
        return await _settle(work, stop.set if stop is not None else None)

    def _schedule_unload(self) -> None:
        if self._idle is not None:
            self._idle.cancel()
        if not self._stopped:
            self._idle = asyncio.create_task(self._unload_when_idle())

    async def _unload_when_idle(self) -> None:
        idle = self._settings().mlx_idle_unload
        while True:
            await asyncio.sleep(max(0.0, self._last_used + idle - time.monotonic()))
            async with self._lock:
                if self._key is None:
                    return
                if time.monotonic() - self._last_used >= idle:
                    await self._release()
                    return

    async def _release(self) -> None:
        """Drops the loaded model (inside the lock)."""
        if self._handle is None and self._key is None:
            return
        key, handle, self._handle, self._key = self._key, self._handle, None, None
        await self._finish(asyncio.to_thread(self.backend.unload, handle))
        log.info("MLX model unloaded")
        if key is not None:
            await _announce_loaded(key, False)

    @asynccontextmanager
    async def files(self, key: str) -> AsyncGenerator[None]:
        """Holds the runtime while `key`'s files change (delete, install): the model is
        unloaded first and no request loads it until the change is done."""
        async with self._lock:
            if self._key == key:
                await self._release()
            yield

    async def stop(self) -> None:
        """Shutdown: stops a running generation, then frees the model."""
        self._stopped = True
        self._stop.set()
        idle, self._idle = self._idle, None
        if idle is not None:
            idle.cancel()
            await asyncio.gather(idle, return_exceptions=True)
        async with self._lock:
            await self._release()


async def _settle(work: Awaitable[Any], on_cancel: Callable[[], None] | None = None) -> Any:
    """Awaits thread work that cannot be interrupted (a model load, a generation, a
    folder being removed or renamed). If the caller is cancelled, it still waits for the
    thread to finish, however often it is cancelled meanwhile, and only then re-raises:
    whatever the caller holds (the runtime lock, a download job) stays held until the
    work really ended."""
    future: asyncio.Future[Any] = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        if on_cancel is not None:
            on_cancel()
        while not future.done():
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not future.cancelled():
            future.exception()  # retrieved: nobody else will
        raise


async def _in_thread(fn: Callable[..., Any], *args: Any) -> Any:
    """Filesystem work for downloads: finishes before a cancellation goes on."""
    return await _settle(asyncio.to_thread(fn, *args))


async def _announce_loaded(key: str, loaded: bool) -> None:
    """Settings shows which model is in memory: loading and unloading are announced."""
    await hub.publish(
        "object.updated",
        {"object_type": "mlx_model", "id": key, "object": {"key": key, "loaded": loaded}},
    )


# --- downloading --------------------------------------------------------------------------


@dataclass
class DownloadState:
    state: Literal["absent", "downloading", "ready", "failed"] = "absent"
    done: int = 0
    total: int = 0
    error: str | None = None


@dataclass(frozen=True)
class RemoteFile:
    name: str
    size: int
    sha256: str | None  # Git LFS files (the weights) publish one


def _wanted(name: str) -> bool:
    return name.endswith(WANTED_SUFFIXES) and not name.startswith(".")


class MlxDownloads:
    """At most one download per model; each is cancellable and reports progress."""

    PROGRESS_EVERY = 0.5  # seconds between hub events while downloading

    def __init__(
        self,
        settings: Callable[[], Settings],
        runtime: MlxRuntime,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._runtime = runtime
        self._transport = transport
        self._states: dict[str, DownloadState] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        # Removing a cancelled download's folders: a retry started meanwhile waits for
        # it before touching them (they are the same folders).
        self._cleanups: dict[str, asyncio.Task[None]] = {}
        self._sent = 0.0

    def status(self, key: str) -> DownloadState:
        if key not in MLX_MODELS:
            raise MlxError(f"unknown model: {key}")
        state = self._states.get(key)
        if state is not None and state.state in ("downloading", "failed"):
            return state
        size = MLX_MODELS[key].size
        if is_downloaded(self._settings(), key):
            return DownloadState("ready", size, size)
        return DownloadState("absent", 0, size)

    def start(self, key: str) -> DownloadState:
        model = MLX_MODELS.get(key)
        if model is None:
            raise MlxError(f"unknown model: {key}")
        current = self.status(key)
        if current.state in ("downloading", "ready"):
            return current
        settings = self._settings()
        if (why := unsupported_reason(model, settings.language)) is not None:
            raise MlxError(why)
        settings.mlx_models_dir.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(settings.mlx_models_dir).free
        if free < model.size * 1.1:
            raise MlxError(
                f"Not enough disk space: {model.size / 1e9:.1f} GB needed"
                if settings.language == "en"
                else f"디스크 공간이 부족해요: {model.size / 1e9:.1f} GB가 필요해요"
            )
        state = DownloadState("downloading", 0, model.size)
        self._states[key] = state
        self._tasks[key] = asyncio.create_task(self._run(model, state))
        return state

    async def cancel(self, key: str) -> DownloadState:
        # The job keeps the key (and its "downloading" state, so `start` waits) until
        # its task, including any folder work it was doing, has really ended.
        task = self._tasks.get(key)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self._tasks.get(key) is task:
                del self._tasks[key]
        if key not in self._tasks:
            self._states.pop(key, None)
            cleanup = asyncio.create_task(self._clean(key, self._cleanups.get(key)))
            self._cleanups[key] = cleanup
            await asyncio.shield(cleanup)  # it ends its folder work even if we are cancelled
        await self._announce(key)
        return self.status(key)

    async def _clean(self, key: str, before: asyncio.Task[None] | None) -> None:
        try:
            if before is not None:
                await asyncio.gather(before, return_exceptions=True)
            await _in_thread(shutil.rmtree, self._partial(key), True)
            await _in_thread(shutil.rmtree, self._staging(key), True)
        finally:
            if self._cleanups.get(key) is asyncio.current_task():
                del self._cleanups[key]

    async def delete(self, key: str) -> DownloadState:
        await self.cancel(key)
        async with self._runtime.files(key):  # unloaded, and not loaded again meanwhile
            await _in_thread(shutil.rmtree, model_dir(self._settings(), key), True)
        await self._announce(key)
        return self.status(key)

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, *self._cleanups.values(), return_exceptions=True)

    async def wait(self, key: str) -> None:
        """Tests: until the download of `key` ends."""
        task = self._tasks.get(key)
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    def _partial(self, key: str) -> Path:
        """Downloads in progress (kept across attempts: verified files are reused)."""
        return self._settings().mlx_models_dir / f".partial-{key}"

    def _staging(self, key: str) -> Path:
        """A fresh folder of exactly the listed files, renamed into place."""
        return self._settings().mlx_models_dir / f".staging-{key}"

    async def _announce(self, key: str, *, throttle: bool = False) -> None:
        now = time.monotonic()
        if throttle and now - self._sent < self.PROGRESS_EVERY:
            return
        self._sent = now
        state = self.status(key)
        await hub.publish(
            "object.updated",
            {
                "object_type": "mlx_model",
                "id": key,
                "object": {
                    "key": key,
                    "state": state.state,
                    "done": state.done,
                    "total": state.total,
                    "error": state.error,
                },
            },
        )

    async def _run(self, model: MlxModel, state: DownloadState) -> None:
        settings = self._settings()
        partial = self._partial(model.key)
        try:
            if (cleanup := self._cleanups.get(model.key)) is not None:
                # A retry right after a cancel: the old folders go first.
                await asyncio.gather(asyncio.shield(cleanup), return_exceptions=True)
            async with httpx2.AsyncClient(
                follow_redirects=True,  # files are served from Hugging Face's CDN
                timeout=httpx2.Timeout(30, read=120),
                transport=self._transport,
                headers={"User-Agent": "Argos"},
            ) as http:
                files = await self._list(http, settings, model)
                state.total = sum(f.size for f in files) or model.size
                await asyncio.to_thread(partial.mkdir, parents=True, exist_ok=True)
                for file in files:
                    await self._fetch(http, settings, model, file, partial, state)
            # Only the files this revision lists: a partial folder kept from an earlier
            # attempt may hold shards that are no longer part of the model.
            staging = self._staging(model.key)
            await _in_thread(_stage, partial, staging, model, files)
            target = model_dir(settings, model.key)
            async with self._runtime.files(model.key):
                await _in_thread(_install, staging, target)
            await _in_thread(shutil.rmtree, partial, True)  # leftovers only
            if not is_downloaded(settings, model.key):
                raise MlxError("the downloaded files did not check out")
            self._states.pop(model.key, None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("MLX model download failed: %s", exc)
            state.state = "failed"
            state.error = str(exc) if isinstance(exc, MlxError) else type(exc).__name__
        finally:
            if self._tasks.get(model.key) is asyncio.current_task():
                del self._tasks[model.key]
        await self._announce(model.key)

    async def _list(
        self, http: httpx2.AsyncClient, settings: Settings, model: MlxModel
    ) -> list[RemoteFile]:
        url = f"{settings.mlx_hf_endpoint}/api/models/{model.repo}/revision/{model.revision}"
        response = await http.get(url, params={"blobs": "true"})
        if response.status_code >= 400:
            raise MlxError(f"Hugging Face refused the file list ({response.status_code})")
        files: list[RemoteFile] = []
        siblings: list[dict[str, Any]] = response.json().get("siblings", [])
        for sibling in siblings:
            name = str(sibling.get("rfilename", ""))
            if (
                not _wanted(name)
                or name == MANIFEST
                or ".." in Path(name).parts
                or Path(name).is_absolute()
            ):
                continue
            lfs: dict[str, Any] = sibling.get("lfs") or {}
            sha = lfs.get("sha256")
            files.append(RemoteFile(name, int(sibling.get("size") or 0), str(sha) if sha else None))
        if not any(f.name == "config.json" for f in files):
            raise MlxError("the model has no config.json")
        weights = [f for f in files if f.name.endswith(WEIGHTS_SUFFIX)]
        if not weights:
            raise MlxError("the model has no weights")
        if any(f.sha256 is None for f in weights):  # nothing to check them against
            raise MlxError("the weights have no published checksum")
        return files

    async def _fetch(
        self,
        http: httpx2.AsyncClient,
        settings: Settings,
        model: MlxModel,
        file: RemoteFile,
        partial: Path,
        state: DownloadState,
    ) -> None:
        path = partial / file.name
        if path.is_file() and path.stat().st_size == file.size and file.size:
            # Kept from an interrupted download: reused only if it still checks out.
            if file.sha256 is None or await asyncio.to_thread(_sha256, path) == file.sha256:
                state.done += file.size
                return
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        url = f"{settings.mlx_hf_endpoint}/{model.repo}/resolve/{model.revision}/{file.name}"
        digest = hashlib.sha256()
        start = state.done
        async with http.stream("GET", url) as response:
            if response.status_code >= 400:
                raise MlxError(f"Hugging Face refused {file.name} ({response.status_code})")
            out = await asyncio.to_thread(path.open, "wb")
            try:
                async for chunk in response.aiter_bytes(1 << 20):
                    await asyncio.to_thread(out.write, chunk)
                    digest.update(chunk)
                    state.done += len(chunk)
                    await self._announce(model.key, throttle=True)
            finally:
                await asyncio.to_thread(out.close)
        if file.sha256 is not None and digest.hexdigest() != file.sha256:
            await asyncio.to_thread(path.unlink, missing_ok=True)
            raise MlxError(f"{file.name} does not match its published checksum")
        if file.size and state.done - start != file.size:
            raise MlxError(f"{file.name} was cut short")


def _stage(partial: Path, staging: Path, model: MlxModel, files: list[RemoteFile]) -> None:
    """Moves exactly the listed (and verified) files into a new, empty staging folder,
    then writes their manifest there. Anything else in `partial` stays behind."""
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for file in files:
        dest = staging / file.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(partial / file.name, dest)
    _write_manifest(staging, model, files)


def _install(staging: Path, target: Path) -> None:
    """Replaces the model folder (inside the runtime lock, never interrupted halfway)."""
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)  # atomic: all or nothing


def _write_manifest(folder: Path, model: MlxModel, files: list[RemoteFile]) -> None:
    """Last step before the folder is installed: every file listed was fetched (the
    weights checked against their SHA-256) and is recorded at its size on disk."""
    entries = [
        {"name": f.name, "size": (folder / f.name).stat().st_size, "sha256": f.sha256}
        for f in files
    ]
    data = {"repo": model.repo, "revision": model.revision, "files": entries}
    (folder / MANIFEST).write_text(json.dumps(data, indent=1))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
