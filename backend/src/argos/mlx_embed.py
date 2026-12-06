"""In-app MLX embedding models for the knowledge index, so semantic search needs no
Ollama: a small curated catalog, their download, and an embedder on the shared MLX runtime.

- Download: a "모델 받기" JobSupervisor job (kind `download`, cancellable, progress in
  /activity). Files of a pinned revision only, weights checked against their published
  SHA-256, gathered in a hidden partial folder and renamed into place when complete; the
  folder counts as downloaded only with its manifest (written last) and every file at its
  verified size. Only catalog models can be downloaded.
- Running: `MlxEmbedder` loads the model through `MlxLocalRuntime.run` (one model in memory
  for chat and embeddings alike, one call at a time, unloaded after the idle time).

`mlx_embeddings` is optional (the backend's `mlx` extra, Apple Silicon only) and imported
only when a model loads: elsewhere `unavailable()` says why and search stays lexical."""

import asyncio
import contextlib
import hashlib
import importlib
import importlib.util
import json
import logging
import platform
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx2

from argos import services
from argos.config import Settings
from argos.runtime import LLMError, MlxLocalRuntime
from argos.supervisor import Job, JobSupervisor

log = logging.getLogger(__name__)

Unavailable = Literal["mlx_platform", "mlx_missing"]
State = Literal["absent", "downloading", "ready"]


@dataclass(frozen=True)
class EmbeddingModel:
    key: str
    label: str
    repo: str
    revision: str  # a commit: the files and hashes checked are exactly these
    size: int  # bytes of the files kept (disk check, progress)
    dim: int
    license: str
    note: str
    # The model card's input format: what goes before a search query and a document.
    query_prefix: str = ""
    doc_prefix: str = ""


# Sizes: the files `_wanted` keeps at the pinned revision (Hugging Face API, 2026-12-06).
# Both multilingual (Korean included) and small; their pooling in mlx-embeddings matches
# the model card (Qwen3: last token, e5/BERT: mean). bge-m3 is left out: mlx-embeddings
# pools XLM-RoBERTa by mean, bge-m3's dense vectors are its CLS token.
CATALOG: dict[str, EmbeddingModel] = {
    m.key: m
    for m in (
        EmbeddingModel(
            key="qwen3-embedding-0.6b",
            label="Qwen3-Embedding-0.6B",
            repo="mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ",
            revision="6c3ae70858513f1a78e9cdca3cae330d9075cd2a",
            size=351_230_811,
            dim=1024,
            license="Apache-2.0",
            note="100개 넘는 언어, 한국어 검색 품질이 좋아요 (추천)",
            query_prefix=(
                "Instruct: Given a web search query, retrieve relevant passages that "
                "answer the query\nQuery:"
            ),
        ),
        EmbeddingModel(
            key="multilingual-e5-small",
            label="multilingual-e5-small",
            repo="mlx-community/multilingual-e5-small-mlx",
            revision="5030c7625865046d350eeea28f427d80353d0ac0",
            size=252_418_075,
            dim=384,
            license="MIT",
            note="가장 가볍고 빨라요",
            query_prefix="query: ",
            doc_prefix="passage: ",
        ),
    )
}

# Weights, configs and tokenizer: never code, README or licences.
WANTED_SUFFIXES = (".safetensors", ".json", ".jinja", ".txt", ".model")
WEIGHTS_SUFFIX = ".safetensors"
MANIFEST = "argos-manifest.json"
MAX_REPO_BYTES = 4 << 30  # a listing far larger than any catalog model is refused


def unavailable() -> Unavailable | None:
    """Why in-app embeddings cannot run here, or None."""
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return "mlx_platform"
    try:
        if importlib.util.find_spec("mlx_embeddings") is None:
            return "mlx_missing"
    except (ImportError, ValueError):
        return "mlx_missing"
    return None


def model_entry(key: str) -> EmbeddingModel:
    model = CATALOG.get(key)
    if model is None:
        raise services.NotFoundError(f"no embedding model {key}", "mlx_model")
    return model


def models_dir(settings: Settings) -> Path:
    return settings.data_dir / "models" / "mlx-embeddings"


def model_dir(settings: Settings, key: str) -> Path:
    return models_dir(settings) / model_entry(key).key


def is_downloaded(settings: Settings, key: str) -> bool:
    """A complete, verified download of the pinned revision: its manifest lists config
    and checksummed weights, and every file it lists is there at its verified size."""
    model = CATALOG.get(key)
    if model is None:
        return False
    folder = model_dir(settings, key)
    try:
        manifest: dict[str, Any] = json.loads((folder / MANIFEST).read_text())
        files: list[dict[str, Any]] = manifest["files"]
        if manifest.get("revision") != model.revision:
            return False
        names = {str(f["name"]) for f in files}
        weights = [f for f in files if str(f["name"]).endswith(WEIGHTS_SUFFIX)]
        if "config.json" not in names or not weights or not all(f.get("sha256") for f in weights):
            return False
        return all((folder / str(f["name"])).stat().st_size == int(f["size"]) for f in files)
    except (OSError, ValueError, KeyError, TypeError):
        return False


@dataclass(frozen=True)
class RemoteFile:
    name: str
    size: int
    sha256: str | None  # Git LFS files (the weights) publish one


def _wanted(name: str) -> bool:
    parts = Path(name).parts
    return (
        name.endswith(WANTED_SUFFIXES)
        and name != MANIFEST
        and not Path(name).is_absolute()
        and ".." not in parts
        and not any(p.startswith(".") for p in parts)
    )


def _make_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


async def _in_thread[T](fn: Callable[..., T], *args: Any) -> T:
    """`asyncio.to_thread` that, when cancelled, still waits for the thread to end: a
    thread cannot be stopped, and the download keeps its folders (and "downloading")
    until nothing touches them any more."""
    work = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        with contextlib.suppress(BaseException):
            await work
        raise


def _install(partial: Path, target: Path, model: EmbeddingModel, files: list[RemoteFile]) -> None:
    """Writes the manifest (what was verified) last, then renames the folder into place."""
    entries = [
        {"name": f.name, "size": (partial / f.name).stat().st_size, "sha256": f.sha256}
        for f in files
    ]
    manifest = {"repo": model.repo, "revision": model.revision, "files": entries}
    (partial / MANIFEST).write_text(json.dumps(manifest, indent=1))
    shutil.rmtree(target, ignore_errors=True)
    partial.rename(target)


class MlxEmbeddings:
    """The catalog's state on this Mac, its downloads (one job per model) and embedders.
    Tests swap `check` (MLX availability) and `make` (the embedder) and give `transport`."""

    def __init__(
        self,
        settings: Settings,
        supervisor: JobSupervisor,
        runtime: MlxLocalRuntime,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.supervisor = supervisor
        self.runtime = runtime
        self.transport = transport
        self.check: Callable[[], Unavailable | None] = unavailable
        self.make: Callable[[EmbeddingModel, Path], Any] = lambda model, path: MlxEmbedder(
            runtime, model, path
        )
        self.jobs: dict[str, Job] = {}
        # Held while a model is selected, its download starts or it is deleted: the
        # three never interleave (a selected model is never removed underneath).
        self.lock = asyncio.Lock()

    def job(self, key: str) -> Job | None:
        job = self.jobs.get(key)
        return job if job is not None and not job.task.done() else None

    def state(self, key: str) -> State:
        if self.job(key) is not None:
            return "downloading"
        return "ready" if is_downloaded(self.settings, key) else "absent"

    def embedder(self, key: str | None) -> Any:
        """The embedder of a downloaded model that can run here, else None."""
        if not key or key not in CATALOG or self.check() is not None:
            return None
        if not is_downloaded(self.settings, key):
            return None
        return self.make(CATALOG[key], model_dir(self.settings, key))

    def download(self, key: str) -> Job | None:
        """Starts the download job (or returns the running one); None when downloaded."""
        model = model_entry(key)
        if (running := self.job(key)) is not None:
            return running
        if is_downloaded(self.settings, key):
            return None
        if (why := self.check()) is not None:
            raise services.ConflictError("MLX cannot run on this computer", why)
        root = models_dir(self.settings)
        root.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(root).free < model.size * 1.1:
            raise services.ConflictError("not enough disk space", "disk_full")
        holder: list[Job] = []
        job = self.supervisor.start(
            f"모델 받기: {model.label}",
            self._download(model, lambda line: self.supervisor.note(holder[0], line)),
            kind="download",
            ref=key,
        )
        holder.append(job)
        self.jobs[key] = job
        return job

    async def delete(self, key: str) -> None:
        model = model_entry(key)
        if self.job(key) is not None:
            raise services.ConflictError("the model is still downloading", "mlx_downloading")
        target = model_dir(self.settings, model.key)
        async with self.runtime.lock:  # never removed under a running embedding
            if self.runtime.model_id == embed_model_id(target):
                self.runtime.unload()
            await _in_thread(shutil.rmtree, target, True)

    def _partial(self, key: str) -> Path:
        return models_dir(self.settings) / f".partial-{key}"

    async def _download(self, model: EmbeddingModel, note: Callable[[str], None]) -> None:
        partial = self._partial(model.key)
        endpoint = self.settings.hf_endpoint.rstrip("/")
        try:
            await _in_thread(shutil.rmtree, partial, True)
            await _in_thread(lambda: partial.mkdir(parents=True))
            async with httpx2.AsyncClient(
                follow_redirects=True,  # files are served from Hugging Face's CDN
                timeout=httpx2.Timeout(30, read=120),
                transport=self.transport,
                headers={"User-Agent": "Argos"},
            ) as http:
                files = await self._list(http, endpoint, model)
                total = sum(f.size for f in files) or model.size
                note(f"파일 {len(files)}개 · {total / 1e6:.0f} MB")
                # What may come down at most: the pinned model's size and a margin, counted on
                # the bytes received (a listing may leave sizes out).
                limit = int(model.size * 1.25)
                done, shown = 0, -1
                for file in files:
                    url = f"{endpoint}/{model.repo}/resolve/{model.revision}/{file.name}"
                    path = partial / file.name
                    await _in_thread(_make_parent, path)
                    digest = hashlib.sha256()
                    size = 0
                    async with http.stream("GET", url) as response:
                        if response.status_code >= 400:
                            raise LLMError(f"{file.name}: HTTP {response.status_code}")
                        handle = await _in_thread(path.open, "wb")
                        try:
                            async for piece in response.aiter_bytes(1 << 20):
                                await _in_thread(handle.write, piece)
                                digest.update(piece)
                                size += len(piece)
                                if size > file.size > 0:
                                    raise LLMError(f"{file.name} is larger than listed")
                                if done + size > limit:
                                    raise LLMError("the download is larger than the model")
                                percent = (done + size) * 100 // total
                                if percent // 10 > shown:
                                    shown = percent // 10
                                    note(f"받는 중 {percent}%")
                        finally:
                            await _in_thread(handle.close)
                    if file.size and size != file.size:
                        raise LLMError(f"{file.name} was cut short")
                    if file.sha256 is not None and digest.hexdigest() != file.sha256:
                        raise LLMError(f"{file.name} does not match its published checksum")
                    done += size
            target = model_dir(self.settings, model.key)
            await _in_thread(_install, partial, target, model, files)
            if not await _in_thread(is_downloaded, self.settings, model.key):
                raise LLMError("the downloaded files did not check out")
            note("완료: 검증한 파일만 설치")
        finally:
            with contextlib.suppress(OSError):  # a failed or cancelled download leaves nothing
                await _in_thread(shutil.rmtree, partial, True)

    async def _list(
        self, http: httpx2.AsyncClient, endpoint: str, model: EmbeddingModel
    ) -> list[RemoteFile]:
        url = f"{endpoint}/api/models/{model.repo}/revision/{model.revision}"
        response = await http.get(url, params={"blobs": "true"})
        if response.status_code >= 400:
            raise LLMError(f"the file list was refused: HTTP {response.status_code}")
        siblings: list[dict[str, Any]] = response.json().get("siblings", [])
        files: list[RemoteFile] = []
        for sibling in siblings:
            name = str(sibling.get("rfilename", ""))
            if not _wanted(name):
                continue
            lfs: dict[str, Any] = sibling.get("lfs") or {}
            sha = lfs.get("sha256")
            files.append(RemoteFile(name, int(sibling.get("size") or 0), str(sha) if sha else None))
        weights = [f for f in files if f.name.endswith(WEIGHTS_SUFFIX)]
        if not any(f.name == "config.json" for f in files) or not weights:
            raise LLMError("the model has no config or weights")
        if any(f.sha256 is None for f in weights):  # nothing to check them against
            raise LLMError("the weights have no published checksum")
        if sum(f.size for f in files) > MAX_REPO_BYTES:
            raise LLMError("the model is far larger than listed")
        return files


def embed_model_id(path: Path) -> str:
    """The runtime key of an embedding model: never equal to a chat model's id."""
    return f"embed:{path}"


def _load(model_id: str) -> Any:
    """mlx-embeddings' documented text API (load, batch_encode_plus, text_embeds)."""
    try:
        utils: Any = importlib.import_module("mlx_embeddings.utils")
    except ImportError as exc:
        raise LLMError("mlx-embeddings is not installed (uv sync --extra mlx)") from exc
    model, tokenizer = utils.load(model_id.removeprefix("embed:"))

    class _Loaded:
        def embed(self, texts: list[str]) -> list[list[float]]:
            batch = tokenizer.batch_encode_plus(
                texts, return_tensors="mlx", padding=True, truncation=True, max_length=512
            )
            out = model(batch["input_ids"], attention_mask=batch["attention_mask"])
            return [[float(x) for x in row] for row in out.text_embeds.tolist()]

    return _Loaded()


class MlxEmbedder:
    """A catalog model run in-app; queries and documents get the model card's prefixes."""

    def __init__(
        self,
        runtime: MlxLocalRuntime,
        model: EmbeddingModel,
        path: Path,
        loader: Callable[[str], Any] = _load,
        batch: int = 16,
    ) -> None:
        self.runtime = runtime
        self.entry = model
        self.model = f"mlx:{model.repo}"  # stored on documents: vectors of one model only
        self.path = path
        self.loader = loader
        self.batch = batch

    async def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        prefix = self.entry.query_prefix if query else self.entry.doc_prefix
        out: list[list[float]] = []
        for start in range(0, len(texts), self.batch):  # chat can take its turn between
            part = [prefix + t for t in texts[start : start + self.batch]]

            def work(loaded: Any, part: list[str] = part) -> list[list[float]]:
                return loaded.embed(part)

            out += await self.runtime.run(embed_model_id(self.path), work, loader=self.loader)
        return out
