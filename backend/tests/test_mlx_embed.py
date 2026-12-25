"""In-app MLX embedding models: the catalog, availability, download (pinned revision,
checksums, nothing left behind on failure), selecting one for the knowledge index, the
shared MLX runtime, and never mixing vectors of two models. No MLX, network or model
download: a fake Hugging Face (httpx MockTransport), FakeMlxEmbedder and fake loaders."""

import asyncio
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fakes import EmbedderFactory, FakeMlxEmbedder, FakeParser
from fastapi.testclient import TestClient
from test_agents import space
from test_knowledge import docs, index, upload
from test_os import portal

from argos import mlx_embed, mlx_models
from argos.config import Settings
from argos.main import create_app
from argos.mlx_embed import CATALOG, FOLDER, MlxEmbedder
from argos.mlx_models import MANIFEST
from argos.parsers import Parsed
from argos.runtime import LLMError, MlxLocalRuntime
from argos.schemas import KnowledgeConfig

API = "/api/v1"
QWEN, E5 = "qwen3-embedding-0.6b", "multilingual-e5-small"


@pytest.fixture
def mlx_app(
    settings: Settings, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[Any, TestClient]]:
    settings.knowledge_roots = [tmp_path_factory.mktemp("docs")]
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        app.state.embedder_factory = EmbedderFactory()
        store = app.state.mlx_embeddings
        store.check = lambda: None  # as on an Apple Silicon Mac with mlx-embeddings
        store.make = FakeMlxEmbedder
        yield app, client


def model_dir(settings: Settings, key: str) -> Path:
    return settings.data_dir / "models" / FOLDER / key


def install(settings: Settings, key: str) -> None:
    """A verified download on disk, as the download job leaves it."""
    folder = model_dir(settings, key)
    folder.mkdir(parents=True)
    files = {"config.json": b"{}", "model.safetensors": b"weights"}
    for name, body in files.items():
        (folder / name).write_bytes(body)
    entries = [
        {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
        for n, b in files.items()
    ]
    manifest = {"repo": CATALOG[key].repo, "revision": CATALOG[key].revision, "files": entries}
    (folder / MANIFEST).write_text(json.dumps(manifest))


def mlx_settings(client: TestClient) -> dict[str, Any]:
    return client.get(f"{API}/knowledge/settings").json()


def model_state(client: TestClient, key: str) -> dict[str, Any]:
    return next(m for m in mlx_settings(client)["mlx"]["models"] if m["key"] == key)


def wait_download(client: TestClient, key: str) -> dict[str, Any]:
    for _ in range(500):
        state = model_state(client, key)
        if state["state"] != "downloading":
            return state
        time.sleep(0.01)
    raise AssertionError("the download did not end")


def select(client: TestClient, key: str) -> Any:
    return client.put(f"{API}/knowledge/settings", json={"source": "mlx", "mlx_model": key})


# Catalog and availability -------------------------------------------------------------------


def test_catalog_models_are_pinned_small_and_multilingual() -> None:
    for model in CATALOG.values():
        assert re.fullmatch(r"[0-9a-f]{40}", model.revision), model.key
        assert model.repo.startswith("mlx-community/") and model.size < 1 << 30
        assert model.dim in (384, 1024) and model.note
    assert CATALOG[E5].query_prefix == "query: " and CATALOG[E5].doc_prefix == "passage: "
    assert CATALOG[QWEN].query_prefix.endswith("\nQuery:") and CATALOG[QWEN].doc_prefix == ""


def test_mlx_availability_says_why_not(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert mlx_embed.unavailable() == "mlx_platform"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(mlx_models.platform, "machine", lambda: "arm64")

    def nothing(_name: str) -> None:
        return None

    monkeypatch.setattr(mlx_models.importlib.util, "find_spec", nothing)
    assert mlx_embed.unavailable() == "mlx_missing"


# Downloads ----------------------------------------------------------------------------------


def fake_hub(
    files: dict[str, bytes], *, wrong_sha: bool = False, sizes: bool = True
) -> tuple[Any, list[str]]:
    """Hugging Face's file list (blobs) and resolve URLs for one repo at any revision."""
    seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(str(request.url))
        if "/api/models/" in request.url.path:
            siblings: list[dict[str, Any]] = []
            for name, body in files.items():
                entry: dict[str, Any] = {"rfilename": name}
                if sizes:
                    entry["size"] = len(body)
                if name.endswith((".safetensors", ".bin")):
                    digest = hashlib.sha256(b"other" if wrong_sha else body).hexdigest()
                    entry["lfs"] = {"sha256": digest}
                siblings.append(entry)
            return httpx2.Response(200, json={"siblings": siblings})
        name = request.url.path.split("/resolve/", 1)[1].split("/", 1)[1]
        return httpx2.Response(200, content=files[name])

    return httpx2.MockTransport(handler), seen


HUB_FILES = {
    "config.json": b'{"model_type": "bert"}',
    "tokenizer.json": b"{}",
    "model.safetensors": b"\x00" * 4096,
    "README.md": b"# card",
    ".gitattributes": b"*",
    "modeling_custom.py": b"import os",
    "../escape.json": b"{}",
}


def test_a_catalog_model_downloads_verified_at_its_pinned_revision(
    mlx_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = mlx_app
    store = app.state.mlx_embeddings
    store.transport, seen = fake_hub(HUB_FILES)
    started = client.post(f"{API}/knowledge/mlx-models/{E5}/download")
    assert started.status_code == 200
    assert model_state(client, E5)["state"] in ("downloading", "ready")
    assert wait_download(client, E5)["state"] == "ready"
    folder = model_dir(settings, E5)
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [MANIFEST, "config.json", "model.safetensors", "tokenizer.json"]
    )
    assert not (settings.data_dir / "escape.json").exists()
    assert all(CATALOG[E5].revision in url for url in seen)
    job = next(j for j in client.get(f"{API}/jobs", params={"kind": "download"}).json())
    assert job["status"] == "done" and job["name"] == "모델 받기: multilingual-e5-small"
    assert job["total"] == sum(
        len(b)
        for n, b in HUB_FILES.items()
        if n in ("config.json", "tokenizer.json", "model.safetensors")
    )
    unknown = client.post(f"{API}/knowledge/mlx-models/../etc/download")
    assert unknown.status_code == 404
    assert client.post(f"{API}/knowledge/mlx-models/nope/download").json()["code"] == "mlx_model"


def test_a_download_that_does_not_check_out_leaves_nothing(
    mlx_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = mlx_app
    app.state.mlx_embeddings.transport, _ = fake_hub(HUB_FILES, wrong_sha=True)
    client.post(f"{API}/knowledge/mlx-models/{E5}/download")
    assert wait_download(client, E5)["state"] == "absent"
    job = client.get(f"{API}/jobs", params={"kind": "download"}).json()[0]
    assert job["status"] == "failed" and "checksum" in job["error"]
    assert list(app.state.mlx_embeddings.root().iterdir()) == []  # no partial, no model


def test_without_mlx_nothing_downloads_and_search_stays_lexical(
    mlx_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = mlx_app
    store = app.state.mlx_embeddings
    install(settings, E5)
    assert select(client, E5).status_code == 200
    store.check = lambda: "mlx_missing"
    body = mlx_settings(client)
    assert body["mlx"]["unavailable"] == "mlx_missing"
    assert body["status"]["embedder"] == "unavailable"
    refused = client.post(f"{API}/knowledge/mlx-models/{QWEN}/download")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_missing"
    target = space(client, "plain")
    upload(client, target["id"], "a.md", b"# a\nround robin scheduling")
    index(client)
    assert docs(client, target["id"])["a.md"]["embed_model"] is None
    hits = client.get(f"{API}/knowledge/search", params={"q": "scheduling"}).json()
    assert hits and hits[0]["matched"] == ["lexical"]


def test_a_model_that_fails_to_load_indexes_lexically(
    mlx_app: tuple[Any, TestClient], settings: Settings
) -> None:
    """mlx-embeddings found but the model cannot load: one probe, then text-only."""
    app, client = mlx_app

    class Broken(FakeMlxEmbedder):
        async def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
            raise LLMError("mlx-embeddings is not installed")

    app.state.mlx_embeddings.make = Broken
    install(settings, E5)
    select(client, E5)
    target = space(client, "broken-mlx")
    upload(client, target["id"], "a.md", b"# a\nkeyword only")
    upload(client, target["id"], "b.md", b"# b\nstill keyword")
    report = index(client)
    found = docs(client, target["id"])
    assert all(d["status"] == "ready" and d["embed_model"] is None for d in found.values())
    assert report["failed"] == 0
    jobs = client.get(f"{API}/jobs", params={"kind": "indexing"}).json()
    assert any("임베딩 모델을 쓸 수 없음" in line for j in jobs for line in j["log"])


# Selecting and using a model ----------------------------------------------------------------


def test_selecting_mlx_models_reindexes_and_never_mixes_vectors(
    mlx_app: tuple[Any, TestClient], settings: Settings
) -> None:
    _, client = mlx_app
    missing = select(client, QWEN)
    assert missing.status_code == 409 and missing.json()["code"] == "mlx_not_downloaded"
    assert select(client, "nope").json()["code"] == "embed_model"
    install(settings, QWEN)
    install(settings, E5)
    assert select(client, QWEN).status_code == 200
    target = space(client, "dims")
    upload(client, target["id"], "a.md", "# 가\n해시 테이블 충돌 처리".encode())
    upload(client, target["id"], "b.md", "# 나\n이진 탐색 트리 회전".encode())
    index(client)
    qwen = f"mlx:{CATALOG[QWEN].repo}"
    assert {d["embed_model"] for d in docs(client, target["id"]).values()} == {qwen}
    hits = client.get(f"{API}/knowledge/search", params={"q": "해시 테이블 충돌"}).json()
    assert hits[0]["title"] == "a.md" and "semantic" in hits[0]["matched"]

    # The setting changes before the documents are re-embedded (another request's window):
    # the new model's query vectors (another size) are never compared with the old ones.
    with closing(sqlite3.connect(settings.db_path)) as db:
        value = json.dumps({"source": "mlx", "mlx_model": E5})
        db.execute("UPDATE app_setting SET value_json = ? WHERE key = 'knowledge'", (value,))
        db.commit()
    hits = client.get(f"{API}/knowledge/search", params={"q": "해시 테이블 충돌"}).json()
    assert hits and all(h["matched"] == ["lexical"] for h in hits)

    # Through the API a new model marks everything for re-indexing.
    assert select(client, QWEN).status_code == 200
    assert select(client, E5).status_code == 200
    index(client)
    e5 = f"mlx:{CATALOG[E5].repo}"
    assert {d["embed_model"] for d in docs(client, target["id"]).values()} == {e5}
    with closing(sqlite3.connect(settings.db_path)) as db:
        dims = {r[0] for r in db.execute("SELECT DISTINCT embed_dim FROM knowledge_chunk")}
    assert dims == {CATALOG[E5].dim // 16}
    hits = client.get(f"{API}/knowledge/search", params={"q": "해시 테이블 충돌"}).json()
    assert "semantic" in hits[0]["matched"]

    in_use = client.delete(f"{API}/knowledge/mlx-models/{E5}")
    assert in_use.status_code == 409 and in_use.json()["code"] == "mlx_in_use"
    assert client.delete(f"{API}/knowledge/mlx-models/{QWEN}").status_code == 200
    assert model_state(client, QWEN)["state"] == "absent"
    off = client.put(f"{API}/knowledge/settings", json={"source": "off"})
    assert off.json()["status"]["embedder"] == "off"


def test_an_index_pass_stops_when_the_embedding_model_changes(
    mlx_app: tuple[Any, TestClient], settings: Settings
) -> None:
    """A pass started with one model never writes another document after the setting
    changed (as PUT /knowledge/settings does: new setting, then all pending)."""
    app, client = mlx_app
    install(settings, QWEN)
    install(settings, E5)
    select(client, QWEN)
    target = space(client, "switch")
    upload(client, target["id"], "a.md", b"# a\nfirst document")
    upload(client, target["id"], "b.md", b"# b\nsecond document")
    index(client)
    switched: list[bool] = []

    class SwitchingMidPass(FakeParser):
        def parse(self, path: Path) -> Parsed:
            if not switched:
                switched.append(True)
                with closing(sqlite3.connect(settings.db_path)) as db:
                    value = json.dumps({"source": "mlx", "mlx_model": E5})
                    db.execute(
                        "UPDATE app_setting SET value_json = ? WHERE key = 'knowledge'", (value,)
                    )
                    db.execute("UPDATE knowledge_doc SET status = 'pending'")
                    db.commit()
            return super().parse(path)

    app.state.knowledge.parser = SwitchingMidPass()
    index(client, force=True)
    assert switched
    assert {d["status"] for d in docs(client, target["id"]).values()} == {"pending"}
    index(client)
    e5 = f"mlx:{CATALOG[E5].repo}"
    found = docs(client, target["id"]).values()
    assert {(d["status"], d["embed_model"]) for d in found} == {("ready", e5)}


def test_older_settings_still_mean_a_provider() -> None:
    old = KnowledgeConfig.model_validate({"embedding_provider_id": "p", "embedding_model": "m"})
    assert old.source == "provider"
    assert KnowledgeConfig.model_validate({}).source == "off"


# The embedder on the shared runtime ---------------------------------------------------------


def test_mlx_embedder_shares_the_one_model_runtime_with_prefixes(tmp_path: Path) -> None:
    loaded: list[str] = []
    seen: list[list[str]] = []

    class Model:
        def embed(self, texts: list[str]) -> list[list[float]]:
            seen.append(texts)
            return [[1.0, 0.0] for _ in texts]

        def generate(self, messages: Any, tools: Any, thinking: bool = True) -> Iterator[str]:
            yield "chat"

    def loader(model_id: str) -> Model:
        loaded.append(model_id)
        return Model()

    async def scenario() -> None:
        runtime = MlxLocalRuntime(loader=loader)
        embedder = MlxEmbedder(runtime, CATALOG[E5], tmp_path / "e5", loader=loader, batch=16)
        vectors = await embedder.embed([f"doc {i}" for i in range(20)])
        assert len(vectors) == 20 and [len(s) for s in seen] == [16, 4]
        assert seen[0][0] == "passage: doc 0"
        await embedder.embed(["질문"], query=True)
        assert seen[-1] == ["query: 질문"]
        assert loaded == [f"embed:{tmp_path / 'e5'}"]  # loaded once, kept between calls

        def chat(model: Model) -> list[str]:
            return list(model.generate([], []))

        await runtime.run("chat-model", chat)
        assert runtime.model_id == "chat-model"  # one model in memory: the chat one now
        await embedder.embed(["again"])
        assert loaded[-1] == f"embed:{tmp_path / 'e5'}" and len(loaded) == 3
        runtime.last_used -= 120
        assert runtime.unload_if_idle(60) and runtime.model_id is None

    asyncio.run(scenario())


# Review fixes, round 2 -------------------------------------------------------------------


def test_selecting_a_model_being_deleted_waits_for_the_delete(
    mlx_app: tuple[Any, TestClient], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = mlx_app
    install(settings, E5)
    remove = shutil.rmtree

    def slow_remove(path: Any, ignore_errors: bool = False) -> None:
        time.sleep(0.3)  # the delete is busy removing files
        remove(path, ignore_errors)

    monkeypatch.setattr(mlx_models.shutil, "rmtree", slow_remove)

    async def race() -> tuple[int, int]:
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8000"
        ) as http:
            deleting = asyncio.create_task(http.delete(f"{API}/knowledge/mlx-models/{E5}"))
            await asyncio.sleep(0.1)
            chosen = await http.put(
                f"{API}/knowledge/settings", json={"source": "mlx", "mlx_model": E5}
            )
            return (await deleting).status_code, chosen.status_code

    assert portal(client).call(race) == (200, 409)
    monkeypatch.undo()
    body = mlx_settings(client)
    assert body["config"]["source"] == "off" and model_state(client, E5)["state"] == "absent"


def test_a_cancelled_download_stays_downloading_until_its_thread_ends(
    mlx_app: tuple[Any, TestClient], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = mlx_app
    store = app.state.mlx_embeddings
    store.transport, _ = fake_hub(HUB_FILES)
    installing, release = threading.Event(), threading.Event()
    real_install = mlx_models._install  # pyright: ignore[reportPrivateUsage]

    def slow_install(*args: Any) -> None:
        installing.set()
        release.wait(5)
        real_install(*args)

    monkeypatch.setattr(mlx_models, "_install", slow_install)
    client.post(f"{API}/knowledge/mlx-models/{E5}/download")
    assert installing.wait(5)
    job = store.jobs[E5]

    async def cancel_mid_install() -> str:
        app.state.supervisor.cancel(job.id)
        await asyncio.sleep(0.1)
        during = store.state(E5)  # the install thread still runs
        release.set()
        await asyncio.wait([job.task])
        return during

    assert portal(client).call(cancel_mid_install) == "downloading"
    assert job.task.cancelled()
    assert not [p for p in app.state.mlx_embeddings.root().iterdir() if p.name.startswith(".")]


def test_downloads_are_capped_on_bytes_received_without_listed_sizes(
    mlx_app: tuple[Any, TestClient], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = mlx_app
    monkeypatch.setitem(mlx_embed.CATALOG, E5, replace(CATALOG[E5], size=1000))
    files = {"config.json": b"{}", "model.safetensors": b"\x00" * 5000}
    app.state.mlx_embeddings.transport, _ = fake_hub(files, sizes=False)
    client.post(f"{API}/knowledge/mlx-models/{E5}/download")
    assert wait_download(client, E5)["state"] == "absent"
    job = client.get(f"{API}/jobs", params={"kind": "download"}).json()[0]
    assert job["status"] == "failed" and "larger than the model" in job["error"]
    assert list(app.state.mlx_embeddings.root().iterdir()) == []
