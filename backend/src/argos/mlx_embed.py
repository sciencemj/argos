"""In-app MLX embedding models for the knowledge index, so semantic search needs no
Ollama: a small curated catalog, downloaded by the shared engine (mlx_models.py), and an
embedder on the shared MLX runtime.

- Running: `MlxEmbedder` loads the model through `MlxLocalRuntime.run` (one model in memory
  for chat and embeddings alike, one call at a time, unloaded after the idle time).

`mlx_embeddings` is installed only on Apple Silicon Macs (a platform marker) and imported
only when a model loads: elsewhere `unavailable()` says why and search stays lexical."""

import importlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2

from argos import mlx_models, services
from argos.config import Settings
from argos.mlx_models import Entry, MlxDownloads, Unavailable
from argos.runtime import LLMError, MlxLocalRuntime
from argos.supervisor import JobSupervisor

log = logging.getLogger(__name__)
FOLDER = "mlx-embeddings"


@dataclass(frozen=True)
class EmbeddingModel(Entry):
    dim: int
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


def unavailable() -> Unavailable | None:
    """Why in-app embeddings cannot run here, or None."""
    return mlx_models.unavailable("mlx_embeddings")


def models_dir(settings: Settings) -> Path:
    return settings.data_dir / "models" / FOLDER


def model_dir(settings: Settings, key: str) -> Path:
    model = CATALOG.get(key)
    if model is None:
        raise services.NotFoundError(f"no embedding model {key}", "mlx_model")
    return models_dir(settings) / model.key


def is_downloaded(settings: Settings, key: str) -> bool:
    model = CATALOG.get(key)
    return model is not None and mlx_models.is_complete(models_dir(settings) / model.key, model)


class MlxEmbeddings(MlxDownloads[EmbeddingModel]):
    """The embedding catalog's downloads and embedders. Tests swap `check` (MLX
    availability) and `make` (the embedder) and give `transport`."""

    def __init__(
        self,
        settings: Settings,
        supervisor: JobSupervisor,
        runtime: MlxLocalRuntime,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(settings, supervisor, runtime, CATALOG, FOLDER, unavailable, transport)
        self.make: Callable[[EmbeddingModel, Path], Any] = lambda model, path: MlxEmbedder(
            runtime, model, path
        )

    def runtime_id(self, path: Path) -> str:
        return embed_model_id(path)

    def embedder(self, key: str | None) -> Any:
        """The embedder of a downloaded model that can run here, else None."""
        if not key or key not in CATALOG or self.check() is not None:
            return None
        if not self.downloaded(key):
            return None
        return self.make(CATALOG[key], self.model_dir(key))


def embed_model_id(path: Path) -> str:
    """The runtime key of an embedding model: never equal to a chat model's id."""
    return f"embed:{path}"


def _load(model_id: str) -> Any:
    """mlx-embeddings' documented text API (load, batch_encode_plus, text_embeds)."""
    try:
        utils: Any = importlib.import_module("mlx_embeddings.utils")
    except ImportError as exc:
        raise LLMError("mlx-embeddings is not installed (uv sync on an Apple Silicon Mac)") from exc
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
