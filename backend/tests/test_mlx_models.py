"""In-app MLX chat and router models: the catalog, availability, download through the shared
engine (pinned, verified, cancellable), delete refused while downloading or in use, the
one-click "use" (a connection, and the router for Tev1) and running the downloaded copy.
No MLX, network or model download: a fake Hugging Face (httpx MockTransport)."""

import asyncio
import hashlib
import json
import re
import sys
import threading
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from fakes import QWEN4_STEPS
from fastapi.testclient import TestClient
from test_agents import provider, wait_run
from test_mlx_embed import fake_hub
from test_os import portal

from argos import i18n, mlx_models
from argos.config import Settings
from argos.keychain import MemoryStore
from argos.main import create_app
from argos.mlx_models import ADVICE, CHAT_CATALOG, MANIFEST
from argos.models import ModelProvider
from argos.prompt_memo import MIN_TOKENS, PromptMemo
from argos.providers import make_llm_factory
from argos.runtime import (
    GREEDY,
    MlxChatLLM,
    MlxLocalRuntime,
    Msg,
    Sampling,
    ToolCall,
    ToolSyntax,
)
from argos.schemas import MlxChatConfig

API = "/api/v1"
QWEN, PHI, TEV = "qwen3.5-2b", "phi-4-mini", "tev1-0.8b"
FILES = {
    "config.json": b'{"model_type": "qwen3_5"}',
    "tokenizer.json": b"{}",
    "chat_template.jinja": b"{{ messages }}",
    "model.safetensors": b"\x00" * 4096,
    "modeling_qwen.py": b"import os",
    "README.md": b"# card",
}


@pytest.fixture
def mlx_app(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        app.state.mlx_models.check = lambda: None  # an Apple Silicon Mac with mlx-lm
        yield app, client


def install(app: Any, key: str) -> None:
    """A verified download on disk, as the download job leaves it."""
    store = app.state.mlx_models
    folder = store.model_dir(key)
    folder.mkdir(parents=True)
    files = {"config.json": b"{}", "model.safetensors": b"weights"}
    for name, body in files.items():
        (folder / name).write_bytes(body)
    entries = [
        {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
        for n, b in files.items()
    ]
    model = CHAT_CATALOG[key]
    manifest = {"repo": model.repo, "revision": model.revision, "files": entries}
    (folder / MANIFEST).write_text(json.dumps(manifest))


def model_state(client: TestClient, key: str) -> dict[str, Any]:
    return next(m for m in client.get(f"{API}/mlx/models").json()["models"] if m["key"] == key)


def wait_download(client: TestClient, key: str) -> dict[str, Any]:
    for _ in range(500):
        state = model_state(client, key)
        if state["state"] != "downloading":
            return state
        time.sleep(0.01)
    raise AssertionError("the download did not end")


def test_catalog_is_pinned_with_chat_and_router_roles() -> None:
    for model in CHAT_CATALOG.values():
        assert re.fullmatch(r"[0-9a-f]{40}", model.revision), model.key
        assert model.size > 0 and model.note and model.license
    chat = {m.family for m in CHAT_CATALOG.values() if m.role == "chat"}
    assert chat == {
        "Qwen3.5-2B",
        "Qwen3.5-4B",
        "Phi-4-mini-instruct",
        "Gemma 4 12B",
        "Ornith 1.5 9B",
        "LFM3-1.7B",
        "LFM3-VL-2B",
        "Qwen4-35B-A3B",
    }
    # Keys, repos and revisions downloads and saved connections already point at.
    assert {k: (m.repo, m.revision) for k, m in CHAT_CATALOG.items()}.items() >= {
        QWEN: ("mlx-community/Qwen3.5-2B-4bit", "674aaa7240b91e8012fcad5d791b7dfe5ba90207"),
        "gemma-4-12b": (
            "mlx-community/gemma-4-12B-it-qat-OptiQ-4bit",
            "5fbb5d97b1219b5e12735cc0e865bae1dd8e8fce",
        ),
    }.items()
    assert len({m.repo for m in CHAT_CATALOG.values()}) == len(CHAT_CATALOG)
    assert len({m.label for m in CHAT_CATALOG.values()}) == len(CHAT_CATALOG)
    assert {m.key for m in CHAT_CATALOG.values() if m.role == "router"} == {TEV, "tev1-4b"}
    assert all("tev" in m.repo.lower() for m in CHAT_CATALOG.values() if m.role == "router")


def test_the_catalog_follows_the_apps_language(mlx_app: tuple[Any, TestClient]) -> None:
    _, client = mlx_app
    texts = ("label", "license", "note", "variant", "quality")

    def shown() -> dict[str, dict[str, str]]:
        models = client.get(f"{API}/mlx/models").json()["models"]
        return {m["key"]: {k: m[k] for k in texts} for m in models}

    korean = shown()
    assert korean["qwen3.5-2b-8bit"]["label"] == "Qwen3.5-2B 8비트"
    i18n.set_language("en")
    english = shown()
    assert english["qwen3.5-2b-8bit"]["label"] == "Qwen3.5-2B 8-bit"
    assert english["qwen3.5-2b-8bit"]["variant"] == "8-bit"
    assert "from the SSD" in english[QWEN4]["note"]
    i18n.set_language("ko")
    assert shown() == korean


def test_ornith_is_selectable_with_the_expected_memory_warning(
    mlx_app: tuple[Any, TestClient],
) -> None:
    app, client = mlx_app
    key = "ornith-1.5-9b"
    install(app, key)
    model = CHAT_CATALOG[key]
    assert model.repo == "ornith-ai/Ornith-1.5-9B-MLX-4bit"
    assert [mlx_models.fit(model, n * 1024**3) for n in (8, 16)] == ["tight", "ok"]
    # Its 8-bit copy is the pick once it fits comfortably.
    picks = {n: mlx_models.recommended(CHAT_CATALOG, n * 1024**3) for n in (16, 32)}
    assert key in picks[16] and f"{key}-8bit" in picks[32]
    assert client.post(f"{API}/mlx/models/{key}/use").status_code == 200
    (provider,) = client.get(f"{API}/providers").json()
    assert provider["model_id"] == model.repo
    assert app.state.mlx.resolve(model.repo) == str(app.state.mlx_models.model_dir(key))


def test_availability_needs_apple_silicon_and_mlx_lm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert mlx_models.chat_unavailable() == "mlx_platform"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(mlx_models.platform, "machine", lambda: "arm64")
    asked: list[str] = []

    def find_spec(name: str) -> None:
        asked.append(name)

    monkeypatch.setattr(mlx_models.importlib.util, "find_spec", find_spec)
    assert mlx_models.chat_unavailable() == "mlx_missing" and asked == ["mlx_lm"]


def test_without_mlx_the_catalog_says_why_and_nothing_downloads(
    mlx_app: tuple[Any, TestClient],
) -> None:
    app, client = mlx_app
    app.state.mlx_models.check = lambda: "mlx_missing"
    body = client.get(f"{API}/mlx/models").json()
    assert body["unavailable"] == "mlx_missing"
    assert {m["key"] for m in body["models"]} == set(CHAT_CATALOG)
    refused = client.post(f"{API}/mlx/models/{QWEN}/download")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_missing"


def test_a_chat_model_downloads_verified_into_its_own_folder(
    mlx_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = mlx_app
    app.state.mlx_models.transport, seen = fake_hub(FILES)
    assert client.post(f"{API}/mlx/models/{QWEN}/download").status_code == 200
    assert wait_download(client, QWEN)["state"] == "ready"
    folder = settings.data_dir / "models" / "mlx" / QWEN
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [MANIFEST, "config.json", "tokenizer.json", "chat_template.jinja", "model.safetensors"]
    )
    assert all(CHAT_CATALOG[QWEN].revision in url for url in seen)
    job = client.get(f"{API}/jobs", params={"kind": "download"}).json()[0]
    assert job["status"] == "done" and job["name"] == "모델 받기: Qwen3.5-2B"
    # The embedding catalog is separate: its folder and keys are untouched.
    assert not (settings.data_dir / "models" / "mlx-embeddings" / QWEN).exists()
    assert client.post(f"{API}/mlx/models/nope/download").json()["code"] == "mlx_model"

    app.state.mlx_models.transport, _ = fake_hub(FILES, wrong_sha=True)
    client.post(f"{API}/mlx/models/{TEV}/download")
    assert wait_download(client, TEV)["state"] == "absent"
    assert not [p for p in folder.parent.iterdir() if p.name.startswith(".")]


class Breaks(httpx2.AsyncByteStream):
    """A connection that breaks off in the middle of a file."""

    def __init__(self, sent: bytes) -> None:
        self.sent = sent

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.sent
        raise httpx2.ReadError("connection lost")


@pytest.mark.parametrize("ending", ["goes on", "stays broken", "starts over"])
def test_a_broken_download_goes_on_where_it_broke(
    mlx_app: tuple[Any, TestClient],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
) -> None:
    app, client = mlx_app
    monkeypatch.setattr(mlx_models, "RETRY_WAITS", (0, 0))
    key, mib = "qwen4-35b", 1 << 20
    monkeypatch.setitem(CHAT_CATALOG, key, replace(CHAT_CATALOG[key], size=5 * mib, extra=None))
    experts = bytes(range(256)) * (5 * mib // 256)
    files = FILES | {"experts.bin": experts, "other.bin": b"not for this engine"}
    hub, _ = fake_hub(files)
    asked: list[str | None] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        if not request.url.path.endswith("/experts.bin"):
            return hub.handler(request)
        asked.append(request.headers.get("range"))
        start = int((asked[-1] or "bytes=0-")[6:-1])
        if len(asked) > 1 and ending == "starts over":  # ignores what was asked for
            return httpx2.Response(200, content=experts)
        if len(asked) < 5 or ending == "stays broken":  # more often than the waits, but it moves
            sent = experts[start : start + mib + 7] if len(asked) < 5 else b""
            return httpx2.Response(206 if start else 200, stream=Breaks(sent))
        return httpx2.Response(206, content=experts[start:])

    app.state.mlx_models.transport = httpx2.MockTransport(handler)
    client.post(f"{API}/mlx/models/{key}/download")
    state = wait_download(client, key)["state"]
    root = settings.data_dir / "models" / "mlx"
    if ending == "goes on":
        assert state == "ready" and (root / key / "experts.bin").read_bytes() == experts
        assert asked == [None, *(f"bytes={n * mib}-" for n in (1, 2, 3, 4))]
        assert not (root / key / "other.bin").exists()
    else:
        assert state == "absent" and list(root.iterdir()) == []
        assert len(asked) == (2 if ending == "starts over" else 6)


@pytest.fixture
def with_extra(mlx_app: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Hugging Face with a small Qwen4 and, in another repository, its extra file; returns
    what is asked of it."""
    body = b"better" * 100
    file = mlx_models.RemoteFile("matrices.safetensors", 600, hashlib.sha256(body).hexdigest())
    extra = mlx_models.Extra("org/new-name", "f" * 40, file)
    monkeypatch.setitem(CHAT_CATALOG, QWEN4, replace(CHAT_CATALOG[QWEN4], size=5000, extra=extra))
    mlx_app[0].state.mlx_models.transport, seen = fake_hub(FILES | {file.name: body})
    return seen


def test_a_new_download_brings_the_extra_file(
    mlx_app: tuple[Any, TestClient], with_extra: list[str]
) -> None:
    app, client = mlx_app
    client.post(f"{API}/mlx/models/{QWEN4}/download")
    state = wait_download(client, QWEN4)
    assert (state["state"], state["extra_size"], state["size"]) == ("ready", 0, 5000)
    assert "matrices.safetensors" in mlx_models.owned_files(app.state.mlx_models.model_dir(QWEN4))
    assert with_extra[-1].endswith(f"/org/new-name/resolve/{'f' * 40}/matrices.safetensors")


def test_a_model_without_the_extra_file_works_on_and_can_get_it_alone(
    mlx_app: tuple[Any, TestClient], with_extra: list[str]
) -> None:
    app, client = mlx_app
    refused = client.post(f"{API}/mlx/models/{QWEN4}/extra")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_not_downloaded"
    install(app, QWEN4)
    store, runtime = app.state.mlx_models, app.state.mlx
    folder = store.model_dir(QWEN4)
    runtime.model_id, runtime.memo.model_id = str(folder), str(folder)  # it is in memory
    state = model_state(client, QWEN4)
    assert (state["state"], state["extra_size"], with_extra) == ("ready", 600, [])  # only offered

    transport, gate = store.transport, threading.Event()

    async def wait(request: httpx2.Request) -> httpx2.Response:
        await asyncio.to_thread(gate.wait)
        return transport.handler(request)

    store.transport = httpx2.MockTransport(wait)
    state = next(
        m
        for m in client.post(f"{API}/mlx/models/{QWEN4}/extra").json()["models"]
        if m["key"] == QWEN4
    )
    assert state["state"] == "ready" and state["job_id"]  # usable while it comes
    assert client.delete(f"{API}/mlx/models/{QWEN4}").json()["code"] == "mlx_downloading"
    gate.set()
    for _ in range(500):
        if (state := model_state(client, QWEN4))["job_id"] is None:
            break
        time.sleep(0.01)
    assert (state["state"], state["extra_size"], len(with_extra)) == ("ready", 0, 1)
    assert runtime.model_id is None and runtime.memo.model_id is None  # read anew, with it
    # On the manifest: it is moved and deleted with the model.
    assert mlx_models.only_owned(folder, CHAT_CATALOG[QWEN4].repo)
    assert client.delete(f"{API}/mlx/models/{QWEN4}").status_code == 200
    assert not folder.exists()


@pytest.mark.parametrize("extra", [False, True])
@pytest.mark.parametrize("late", [False, True])
def test_a_cancel_leaves_a_whole_model_or_none(
    mlx_app: tuple[Any, TestClient],
    with_extra: list[str],
    monkeypatch: pytest.MonkeyPatch,
    extra: bool,
    late: bool,
) -> None:
    """`extra`: of the one file for a model that is there. `late`: while the checked files are
    put in place, which goes on to its end."""
    app, client = mlx_app
    store = app.state.mlx_models
    if extra:
        install(app, QWEN4)
    begun, go_on, hold = threading.Event(), threading.Event(), asyncio.Event()
    if late:
        name = "_add" if extra else "_install"
        real = getattr(mlx_models, name)

        def slow(*args: Any) -> None:
            begun.set()
            assert go_on.wait(5)
            real(*args)

        monkeypatch.setattr(mlx_models, name, slow)
    else:

        async def hang(_request: httpx2.Request) -> httpx2.Response:
            begun.set()
            await hold.wait()  # never set
            raise AssertionError

        store.transport = httpx2.MockTransport(hang)
    client.post(f"{API}/mlx/models/{QWEN4}/{'extra' if extra else 'download'}")
    assert begun.wait(5)
    url = f"{API}/jobs/{store.jobs[QWEN4].id}/cancel"
    assert client.post(url).status_code == 202
    go_on.set()
    for _ in range(500):
        if model_state(client, QWEN4)["job_id"] is None:
            break
        time.sleep(0.01)
    state = model_state(client, QWEN4)
    assert client.post(url).status_code == 409
    assert state["state"] == ("ready" if extra or late else "absent")
    assert state["extra_size"] == (600 if extra and not late else 0)
    folder = store.model_dir(QWEN4)
    assert list(store.root().iterdir()) == ([folder] if extra or late else [])
    assert not folder.exists() or mlx_models.only_owned(folder)


def test_a_wrong_extra_file_leaves_the_model_as_it_was(
    mlx_app: tuple[Any, TestClient], with_extra: list[str]
) -> None:
    app, client = mlx_app
    install(app, QWEN4)
    store = app.state.mlx_models
    store.transport, _ = fake_hub({"matrices.safetensors": b"wrong!" * 100})
    before = mlx_models.owned_files(store.model_dir(QWEN4))
    client.post(f"{API}/mlx/models/{QWEN4}/extra")
    for _ in range(500):
        if model_state(client, QWEN4)["job_id"] is None:
            break
        time.sleep(0.01)
    state = model_state(client, QWEN4)
    assert (state["state"], state["extra_size"]) == ("ready", 600)
    assert mlx_models.only_owned(store.model_dir(QWEN4))
    assert mlx_models.owned_files(store.model_dir(QWEN4)) == before
    assert [p.name for p in store.root().iterdir()] == [QWEN4]


def test_experts_without_a_checksum_are_refused(mlx_app: tuple[Any, TestClient]) -> None:
    app, client = mlx_app
    hub, _ = fake_hub(FILES | {"experts.bin": b"weights"})

    def handler(request: httpx2.Request) -> httpx2.Response:
        answer = hub.handler(request)
        if "/api/models/" not in request.url.path:
            return answer
        listed = answer.json()
        for file in listed["siblings"]:
            if file["rfilename"] == "experts.bin":
                del file["lfs"]
        return httpx2.Response(200, json=listed)

    app.state.mlx_models.transport = httpx2.MockTransport(handler)
    client.post(f"{API}/mlx/models/{QWEN}/download")
    assert wait_download(client, QWEN)["state"] == "absent"
    job = client.get(f"{API}/jobs", params={"kind": "download"}).json()[0]
    assert "no published checksum" in job["error"]


def test_delete_waits_out_a_download_and_a_cancel_leaves_nothing(
    mlx_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = mlx_app
    store = app.state.mlx_models
    hub, _ = fake_hub(FILES)
    streaming, hold = threading.Event(), asyncio.Event()

    async def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("model.safetensors"):
            streaming.set()
            await hold.wait()  # never set: the transfer hangs until cancelled
        return await hub.handle_async_request(request)

    store.transport = httpx2.MockTransport(handler)
    client.post(f"{API}/mlx/models/{TEV}/download")
    assert streaming.wait(5)
    refused = client.delete(f"{API}/mlx/models/{TEV}")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_downloading"
    job = store.jobs[TEV]

    async def cancel() -> None:
        app.state.supervisor.cancel(job.id)
        await asyncio.wait([job.task])

    portal(client).call(cancel)
    assert model_state(client, TEV)["state"] == "absent"
    assert list((settings.data_dir / "models" / "mlx").iterdir()) == []


def test_use_adds_a_connection_and_blocks_delete_until_it_is_off(
    mlx_app: tuple[Any, TestClient],
) -> None:
    app, client = mlx_app
    refused = client.post(f"{API}/mlx/models/{QWEN}/use")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_not_downloaded"
    install(app, QWEN)
    used = next(m for m in client.post(f"{API}/mlx/models/{QWEN}/use").json()["models"])
    assert used["key"] == QWEN and used["in_use"] and used["state"] == "ready"
    providers = client.get(f"{API}/providers").json()
    assert [(p["kind"], p["model_id"], p["locality"], p["enabled"]) for p in providers] == [
        ("mlx_local", CHAT_CATALOG[QWEN].repo, "device", True)
    ]
    assert providers[0]["name"] == "이 Mac" and used["provider_id"] == providers[0]["id"]
    # A chat model leaves the router alone; a second click reuses the connection.
    assert client.get(f"{API}/router").json()["provider_id"] is None
    client.post(f"{API}/mlx/models/{QWEN}/use")
    assert len(client.get(f"{API}/providers").json()) == 1

    refused = client.delete(f"{API}/mlx/models/{QWEN}")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_in_use"
    client.patch(f"{API}/providers/{providers[0]['id']}", json={"enabled": False})
    assert not model_state(client, QWEN)["in_use"]
    assert client.delete(f"{API}/mlx/models/{QWEN}").status_code == 200
    assert model_state(client, QWEN)["state"] == "absent"

    # Downloaded again, "use" turns the same connection back on.
    install(app, QWEN)
    client.post(f"{API}/mlx/models/{QWEN}/use")
    assert [p["enabled"] for p in client.get(f"{API}/providers").json()] == [True]


def test_use_on_a_router_model_points_the_router_at_it(mlx_app: tuple[Any, TestClient]) -> None:
    app, client = mlx_app
    install(app, TEV)
    body = client.post(f"{API}/mlx/models/{TEV}/use").json()
    tev = next(m for m in body["models"] if m["key"] == TEV)
    config = client.get(f"{API}/router").json()
    assert config["adapter"] == "tev"
    assert config["provider_id"] == tev["provider_id"]
    assert config["model_id"] == CHAT_CATALOG[TEV].repo
    # Even with its connection off, the router still points at it.
    client.patch(f"{API}/providers/{tev['provider_id']}", json={"enabled": False})
    assert model_state(client, TEV)["in_use"]
    assert client.delete(f"{API}/mlx/models/{TEV}").json()["code"] == "mlx_in_use"


def test_all_in_app_models_share_one_connection(mlx_app: tuple[Any, TestClient]) -> None:
    app, client = mlx_app
    for key in (QWEN, PHI, TEV):
        install(app, key)
    qwen, phi, tev = (CHAT_CATALOG[k].repo for k in (QWEN, PHI, TEV))
    client.post(
        f"{API}/providers", json={"name": "이 Mac · 전", "kind": "mlx_local", "model_id": tev}
    )
    client.post(f"{API}/mlx/models/{QWEN}/use")  # a chat model replaces a router default
    client.post(f"{API}/mlx/models/{TEV}/use")  # the router leaves the chat default alone
    (made,) = client.get(f"{API}/providers").json()
    assert (made["name"], made["model_id"]) == ("이 Mac", qwen)
    config = client.get(f"{API}/router").json()
    assert (config["provider_id"], config["model_id"]) == (made["id"], tev)

    client.post(f"{API}/mlx/models/{PHI}/use")
    (made,) = client.get(f"{API}/providers").json()
    assert made["model_id"] == phi
    assert [model_state(client, k)["in_use"] for k in (QWEN, PHI, TEV)] == [False, True, True]
    # The chat can pick every downloaded chat model, never the router model.
    listed = client.get(f"{API}/providers/{made['id']}/models").json()
    assert [(m["id"], m["label"], m["locality"]) for m in listed["models"]] == [
        (phi, "Phi-4-mini-instruct", "device"),
        (qwen, "Qwen3.5-2B", "device"),
    ]
    # A bot's own model is in use too.
    bot = {"name": "q", "display_name": "Q", "provider_id": made["id"], "model": qwen}
    assert client.post(f"{API}/bots", json=bot).status_code == 201
    assert client.delete(f"{API}/mlx/models/{QWEN}").json()["code"] == "mlx_in_use"


def test_a_downloaded_repo_runs_from_its_folder(mlx_app: tuple[Any, TestClient]) -> None:
    app, _ = mlx_app
    repo = CHAT_CATALOG[QWEN].repo
    # Not downloaded: still its folder (a clear load error), never a Hub download.
    assert app.state.mlx.resolve(repo) == str(app.state.mlx_models.model_dir(QWEN))
    install(app, QWEN)
    folder = str(app.state.mlx_models.model_dir(QWEN))
    assert app.state.mlx.resolve(repo) == folder
    assert app.state.mlx.resolve("some/other-repo") == "some/other-repo"

    runtime = MlxLocalRuntime()
    runtime.resolve = app.state.mlx.resolve
    provider = ModelProvider(
        name="이 Mac", kind="mlx_local", base_url=None, model_id=repo, locality="device"
    )

    async def build() -> object:
        return await make_llm_factory(MemoryStore(), runtime)(provider, repo)

    llm = asyncio.run(build())
    assert isinstance(llm, MlxChatLLM) and llm.model == folder


def test_each_model_is_sampled_as_its_maker_advises_or_as_measured(
    mlx_app: tuple[Any, TestClient], tmp_path: Path
) -> None:
    app, _ = mlx_app
    assert {m.family for m in CHAT_CATALOG.values() if m.role == "chat"} == set(ADVICE)
    pick = app.state.mlx.sampling
    qwen = app.state.mlx.resolve(CHAT_CATALOG[QWEN].repo)
    assert pick(qwen, False, False) == Sampling(0.6, 1.0, 20)  # measured, not the card's
    assert pick(qwen, True, False) == Sampling(1.0, 0.95, 20, presence_penalty=1.5)
    assert pick(qwen, False, True) == Sampling(0.7, 0.8, 20)
    assert pick(qwen, True, True) == Sampling(0.6, 0.95, 20)
    # Values the maker does not tell apart are the same with thinking and with pictures.
    gemma = CHAT_CATALOG["gemma-4-12b"].repo
    assert {pick(gemma, t, p) for t in (True, False) for p in (True, False)} == {
        Sampling(1.0, 0.95, 64)
    }

    # Outside the catalog: the model's own file, else temperature 1 and nothing more.
    own = tmp_path / "generation_config.json"
    assert pick(str(tmp_path), False, False) == Sampling(1.0)
    own.write_text('{"do_sample": true, "temperature": 0.6, "top_p": 0.9, "eos_token_id": [1]}')
    assert pick(str(tmp_path), False, False) == Sampling(0.6, 0.9)
    own.write_text('{"do_sample": false}')
    assert pick(str(tmp_path), False, False) == GREEDY
    own.write_text("[broken")
    assert pick(str(tmp_path), False, False) == Sampling(1.0)

    app.state.mlx_models.settings.mlx_greedy = True  # ARGOS_MLX_GREEDY, for comparisons
    assert pick(qwen, False, False) == GREEDY


class Recorder:
    """A loaded model that notes how each call was made: thinking, with the chat's cache,
    sampled. It reads a token per letter, into the cache it was given."""

    memo: PromptMemo | None = None
    stop: Any = None
    sampling = GREEDY

    def __init__(self, calls: list[tuple[bool, bool, bool]]) -> None:
        self.calls = calls
        self.read = 0  # the length of the last prompt

    def generate(self, messages: Any, tools: Any, thinking: bool = True) -> Iterator[str]:
        self.calls.append((thinking, self.memo is not None, self.sampling != GREEDY))
        tokens = [ord(c) for m in messages for c in m["content"]]
        self.read = len(tokens)
        if self.memo is not None:
            root = len(messages[0]["content"])
            self.memo.cache_for("m", tokens, root, list[int], list[int].extend)
        yield "네"


def test_qwen4_thinks_in_chat_turns_unless_told_not_to_and_never_in_side_calls(
    mlx_app: tuple[Any, TestClient],
) -> None:
    app, client = mlx_app
    calls: list[tuple[bool, bool, bool]] = []

    def load(_model: str) -> Recorder:
        return Recorder(calls)

    app.state.mlx.loader = load
    made: dict[str, str] = {}
    for key in ("qwen4-35b", QWEN):
        install(app, key)
        template = app.state.mlx_models.model_dir(key) / "chat_template.jinja"
        template.write_text("{{ enable_thinking }}")
        made[key] = provider(client, "mlx_local", CHAT_CATALOG[key].repo)["id"]
    qwen4 = made["qwen4-35b"]
    space = client.post(f"{API}/spaces", json={"name": "w", "slug": "w"}).json()["id"]

    def turn(body: str = "안녕", **extra: Any) -> list[tuple[bool, bool, bool]]:
        calls.clear()
        posted = client.post(f"{API}/spaces/{space}/messages", json={"body": body, **extra})
        assert wait_run(client, posted.json()["run"]["id"])["status"] == "done"
        return list(calls)

    on, off, side = (True, True, True), (False, True, True), (False, False, False)
    assert turn(provider_id=qwen4) == [on]
    assert turn(provider_id=qwen4, effort="off") == [off]
    assert turn(provider_id=qwen4, effort="on") == [on]
    assert turn(provider_id=made[QWEN]) == [off]

    # A template that names steps: they are offered, and an older "on" still works.
    steps = client.get(f"{API}/providers/{qwen4}/models").json()["models"][0]
    assert (steps["efforts"], steps["effort_default"]) == (["off", "on"], "on")
    template = app.state.mlx_models.model_dir("qwen4-35b") / "chat_template.jinja"
    template.write_text(QWEN4_STEPS)
    steps = client.get(f"{API}/providers/{qwen4}/models").json()["models"][0]
    assert (steps["efforts"], steps["effort_default"]) == (["off", "low", "high", "xhigh"], "high")
    for effort, how in (("off", off), ("on", on), ("xhigh", on)):
        assert turn(provider_id=qwen4, effort=effort) == [how]
        run = client.get(f"{API}/runs", params={"space_id": space}).json()[0]
        assert run["router_decision_json"]["effort"] == effort
    bot = {"name": "b", "display_name": "봇", "provider_id": qwen4}
    assert turn(bot_id=client.post(f"{API}/bots", json=bot).json()["id"]) == [on]

    # Qwen4 as the router, and as the model it routes to.
    tiers = {t: {"provider_id": qwen4} for t in ("fast_local", "balanced", "strong_cloud")}
    config = {"adapter": "custom_model", "provider_id": qwen4, "tiers": tiers}
    assert client.put(f"{API}/router", json=config).status_code == 200
    assert turn() == [side, on]

    calls.clear()
    client.post(f"{API}/voice/polish", json={"text": "음 내일 회의"})
    assert calls == [side]
    # The weekly summary and dreaming are sampled as the maker advises.
    client.post(f"{API}/tasks", json={"title": "과제", "space_id": space, "status": "done"})
    calls.clear()
    client.post(f"{API}/review/weekly/summarize")
    client.post(f"{API}/today/dream")
    assert calls == [(False, False, True)] * 2

    # A conversation over its budget: summarised by a side call, then answered.
    assert turn("가" * 5000, provider_id=qwen4) == [side, on]


@pytest.mark.parametrize("key", ["qwen4-35b", QWEN])
@pytest.mark.parametrize("path", ["review/weekly/summarize", "today/dream"])
def test_a_long_review_or_dream_leaves_what_the_chat_kept(
    mlx_app: tuple[Any, TestClient], key: str, path: str
) -> None:
    app, client = mlx_app
    install(app, key)
    calls: list[tuple[bool, bool, bool]] = []
    model = Recorder(calls)

    def load(_model: str) -> Recorder:
        return model

    app.state.mlx.loader = load
    provider(client, "mlx_local", CHAT_CATALOG[key].repo)
    space = client.post(f"{API}/spaces", json={"name": "w", "slug": "w"}).json()["id"]
    for i in range(20):
        body = {"title": f"{i} {'긴 과제 ' * 20}", "space_id": space}
        client.post(f"{API}/tasks", json=body)
        client.post(f"{API}/tasks", json={**body, "status": "done"})
    posted = client.post(f"{API}/spaces/{space}/messages", json={"body": "가" * 1500})
    assert wait_run(client, posted.json()["run"]["id"])["status"] == "done"
    memo = app.state.mlx.memo
    kept = list(memo.kept)
    assert len(kept) == 2

    calls.clear()
    assert client.post(f"{API}/{path}").status_code == 200
    assert len(calls) == 1 and model.read >= MIN_TOKENS
    assert len(memo.kept) == 2 and all(a is b for a, b in zip(memo.kept, kept, strict=True))
    maker = app.state.mlx.sampling(str(app.state.mlx_models.model_dir(key)), False, False)
    assert model.sampling == maker != GREEDY


def test_deleting_the_loaded_model_unloads_it(mlx_app: tuple[Any, TestClient]) -> None:
    app, client = mlx_app
    install(app, QWEN)
    runtime = app.state.mlx
    runtime.model_id, runtime._model = str(app.state.mlx_models.model_dir(QWEN)), object()  # pyright: ignore[reportPrivateUsage]
    assert client.delete(f"{API}/mlx/models/{QWEN}").status_code == 200
    assert runtime.model_id is None


def test_what_is_in_memory_is_shown_and_unloaded_unless_it_is_used(
    mlx_app: tuple[Any, TestClient],
) -> None:
    app, client = mlx_app
    runtime = app.state.mlx
    empty = {"model": None, "bytes": 0, "busy": False}
    runtime.memory = lambda: 1_300 if runtime.model_id else 0
    assert client.get(f"{API}/mlx/memory").json() == empty
    folder = app.state.mlx_models.model_dir(QWEN)
    for held in (str(folder), f"{folder}#vision"):
        runtime.model_id, runtime._model = held, object()  # pyright: ignore[reportPrivateUsage]
        shown = client.get(f"{API}/mlx/memory").json()
        assert shown == {"model": "Qwen3.5-2B", "bytes": 1_300, "busy": False}

    # A turn on an in-app model that waits for the user: not now.
    hooks = SimpleNamespace(provider=SimpleNamespace(kind="mlx_local"))
    app.state.runner.writing["r"] = hooks
    assert client.get(f"{API}/mlx/memory").json()["busy"]
    refused = client.post(f"{API}/mlx/unload")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_busy"
    hooks.provider.kind = "openai"  # another connection's turn does not hold it
    assert client.post(f"{API}/mlx/unload").json() == empty
    assert client.patch(f"{API}/budgets", json={"idle_unload_minutes": -1}).status_code == 200


def test_a_model_with_its_own_tool_format_is_read_with_its_parser() -> None:
    seen: list[dict[str, Any]] = []

    def parse(body: str, tools: list[dict[str, Any]]) -> dict[str, Any]:
        return {"name": "add_task", "arguments": {"title": body}}

    class Gemma:
        tool_syntax: ToolSyntax = ("<|tool_call>", "<tool_call|>", parse)

        def generate(
            self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], thinking: bool = True
        ) -> Iterator[str]:
            seen.extend(messages)
            yield from ["좋아요 <|tool", "_call>우유<tool_", "call|>"]

    llm = MlxChatLLM(MlxLocalRuntime(loader=lambda _: Gemma()), "gemma")
    before = Msg("assistant", "", tool_calls=[ToolCall("c1", "add_task", {"title": "빵"})])

    async def read() -> list[Any]:
        return [event async for event in llm.stream([before], [])]

    events = asyncio.run(read())
    done = events[-1]
    assert done.text == "좋아요"
    assert [(c.name, c.arguments) for c in done.tool_calls] == [("add_task", {"title": "우유"})]
    assert "".join(getattr(e, "text", "") for e in events[:-1]).strip() == "좋아요"
    # Chat templates read the arguments as an object, not as OpenAI's JSON text.
    assert seen[0]["tool_calls"][0]["function"]["arguments"] == {"title": "빵"}


def test_the_fit_warning_follows_the_macs_memory() -> None:
    gib = 1024**3
    gemma, small = CHAT_CATALOG["gemma-4-12b"], CHAT_CATALOG[QWEN]
    assert [mlx_models.fit(gemma, n * gib) for n in (8, 16, 32)] == ["too_big", "tight", "ok"]
    assert mlx_models.fit(small, 8 * gib) == "ok"
    on_ssd = CHAT_CATALOG["qwen4-35b"]  # 33 GB of files, most of which stay there
    assert [mlx_models.fit(on_ssd, n * gib) for n in (8, 16, 24)] == ["too_big", "tight", "ok"]


def test_the_recommended_variant_is_the_best_one_that_fits_comfortably() -> None:
    gib = 1024**3
    gemma = {
        n: next(k for k in mlx_models.recommended(CHAT_CATALOG, n * gib) if k.startswith("gemma"))
        for n in (8, 16, 24, 32)
    }
    # 8 GB: nothing fits, the smallest; then the QAT copy, then 8-bit with room to spare.
    assert gemma == {
        8: "gemma-4-12b-4bit",
        16: "gemma-4-12b-4bit",
        24: "gemma-4-12b",
        32: "gemma-4-12b-8bit",
    }
    picks = mlx_models.recommended(CHAT_CATALOG, 64 * gib)
    assert {QWEN + "-8bit", TEV, "tev1-4b"} <= picks and QWEN not in picks


def test_variants_download_and_delete_on_their_own(mlx_app: tuple[Any, TestClient]) -> None:
    app, client = mlx_app
    install(app, QWEN)
    install(app, QWEN + "-8bit")
    models = {m["key"]: m for m in client.get(f"{API}/mlx/models").json()["models"]}
    assert models[QWEN]["family"] == models[QWEN + "-8bit"]["family"] == "Qwen3.5-2B"
    assert models[QWEN + "-8bit"]["variant"] == "8비트" and not models[QWEN + "-8bit"]["verified"]
    assert client.delete(f"{API}/mlx/models/{QWEN}-8bit").status_code == 200
    assert model_state(client, QWEN)["state"] == "ready"
    assert model_state(client, QWEN + "-8bit")["state"] == "absent"


def test_the_catalog_says_which_models_see(mlx_app: tuple[Any, TestClient]) -> None:
    app, client = mlx_app
    listed = client.get(f"{API}/mlx/models").json()["models"]
    assert {m["family"] for m in listed if m["vision"]} == {
        *("Qwen3.5-2B", "Qwen3.5-4B", "Gemma 4 12B", "Qwen4-35B-A3B", "LFM3-VL-2B")
    }
    install(app, QWEN)  # once downloaded its files decide: these hold no vision part
    assert not model_state(client, QWEN)["vision"]


def test_new_weights_at_the_same_path_drop_the_loaded_model_and_kept_prompts(
    mlx_app: tuple[Any, TestClient],
) -> None:
    """An outdated copy (an older revision) is replaced in place: what the runtime holds
    for that path came from the old weights."""
    app, client = mlx_app
    store, runtime = app.state.mlx_models, app.state.mlx
    folder = store.model_dir(QWEN)
    install(app, QWEN)
    manifest = json.loads((folder / MANIFEST).read_text())
    manifest["revision"] = "0" * 40  # an older revision: not downloaded any more
    (folder / MANIFEST).write_text(json.dumps(manifest))
    runtime.model_id = runtime.memo.model_id = store.runtime_id(folder)
    runtime._model = object()
    runtime.memo.kept = [([1, 2], object())]
    store.transport, _ = fake_hub(FILES)
    assert client.post(f"{API}/mlx/models/{QWEN}/download").status_code == 200
    assert wait_download(client, QWEN)["state"] == "ready"
    assert runtime.model_id is None and runtime.memo.kept == []


def test_a_link_that_appears_during_a_download_never_gets_its_target_written(
    mlx_app: tuple[Any, TestClient], tmp_path: Any
) -> None:
    app, client = mlx_app
    store = app.state.mlx_models
    victim = tmp_path / "victim.json"
    victim.write_text("mine")
    hub, _ = fake_hub(FILES)

    def handler(request: httpx2.Request) -> httpx2.Response:
        if "/api/models/" in request.url.path:  # while the list is awaited
            (store.root() / f".partial-{QWEN}" / "config.json").symlink_to(victim)
        return hub.handler(request)

    store.transport = httpx2.MockTransport(handler)
    client.post(f"{API}/mlx/models/{QWEN}/download")
    assert wait_download(client, QWEN)["state"] == "absent"
    assert victim.read_text() == "mine"


APPLE_DOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00"  # an AppleDouble header


@pytest.mark.parametrize(
    ("extra", "content"),
    [
        (".DS_Store", b"x"),
        ("._Icon", APPLE_DOUBLE),
        ("notes.txt", b"x"),
        ("._notes.txt", b"my notes"),  # named like metadata, but the user's text
    ],
)
def test_replacing_an_older_copy_checks_first_and_keeps_it_until_the_new_one_is_in(
    mlx_app: tuple[Any, TestClient], extra: str, content: bytes
) -> None:
    """macOS metadata in the folder is harmless; a file of the user's stops the
    replacement before anything of the older copy is removed. (macOS's own rmdir drops
    orphaned `._*` files, so only .DS_Store broke the old replacement.)"""
    app, client = mlx_app
    store = app.state.mlx_models
    folder = store.model_dir(QWEN)
    install(app, QWEN)
    manifest = json.loads((folder / MANIFEST).read_text())
    manifest["revision"] = "0" * 40  # an older revision
    (folder / MANIFEST).write_text(json.dumps(manifest))
    (folder / extra).write_bytes(content)
    store.transport, _ = fake_hub(FILES)
    answer = client.post(f"{API}/mlx/models/{QWEN}/download")
    if extra.endswith("notes.txt"):
        assert answer.json()["code"] == "models_folder_taken"
        assert (folder / "model.safetensors").read_bytes() == b"weights"
        assert (folder / MANIFEST).exists() and (folder / extra).read_bytes() == content
    else:
        assert wait_download(client, QWEN)["state"] == "ready"
        assert (folder / "model.safetensors").read_bytes() == FILES["model.safetensors"]
        assert not [p for p in store.root().iterdir() if p.name.startswith(".")]


def test_a_user_file_that_appears_mid_download_keeps_the_older_copy_whole(
    mlx_app: tuple[Any, TestClient],
) -> None:
    app, client = mlx_app
    store = app.state.mlx_models
    folder = store.model_dir(QWEN)
    install(app, QWEN)
    manifest = json.loads((folder / MANIFEST).read_text())
    manifest["revision"] = "0" * 40
    (folder / MANIFEST).write_text(json.dumps(manifest))
    hub, _ = fake_hub(FILES)

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/config.json"):
            (folder / "notes.txt").write_text("mine")
        return hub.handler(request)

    store.transport = httpx2.MockTransport(handler)
    client.post(f"{API}/mlx/models/{QWEN}/download")
    wait_download(client, QWEN)
    assert (folder / "model.safetensors").read_bytes() == b"weights"
    assert json.loads((folder / MANIFEST).read_text())["revision"] == "0" * 40


QWEN4 = "qwen4-35b"


def advice(app: Any, client: TestClient, level: int | None, key: str = QWEN4) -> int:
    """How many notices one turn on `key` brings to an open screen, at that pressure."""
    runtime, hub = app.state.mlx, app.state.hub
    if not app.state.mlx_models.downloaded(key):
        install(app, key)
        if key == QWEN4:
            (app.state.mlx_models.model_dir(key) / "experts.bin").touch()
        hub.subscribe()
    polls: list[None] = []
    told: list[Any] = []

    def pressure() -> int | None:
        polls.append(None)
        return level

    class Slow:
        def generate(self, messages: Any, tools: Any, thinking: bool = True) -> Iterator[str]:
            end = time.monotonic() + 0.3
            while len(polls) < 5 and not told and time.monotonic() < end:
                time.sleep(0.001)
            yield "ok"

    def load(_model: str) -> Slow:
        return Slow()

    def publish(message: dict[str, Any]) -> None:
        if message["type"] == "mlx.memory_short":
            told.append(message)

    runtime.unload()
    runtime.loader, runtime.pressure, runtime.pressure_interval = load, pressure, 0.001
    real, hub.publish = hub.publish, publish
    try:
        used = provider(client, "mlx_local", CHAT_CATALOG[key].repo)
        space = client.get(f"{API}/spaces").json()[0]["id"]
        body = {"body": "안녕", "provider_id": used["id"]}
        run = client.post(f"{API}/spaces/{space}/messages", json=body).json()["run"]
        assert wait_run(client, run["id"])["status"] == "done"
    finally:
        hub.publish = real
    seen = len(polls)
    assert key == QWEN4 or not seen
    time.sleep(0.02)
    assert len(polls) <= seen + 1  # only while it loads or answers
    return len(told)


def test_the_smaller_pool_is_advised_once_when_memory_is_critical(
    mlx_app: tuple[Any, TestClient],
) -> None:
    app, client = mlx_app
    assert advice(app, client, 2) == 0  # a warning is not enough
    assert advice(app, client, None) == 0  # not a Mac
    assert advice(app, client, 4) == 1
    assert advice(app, client, 4) == 0  # once per start
    # Argos never switches by itself.
    assert client.get(f"{API}/mlx/settings").json()["qwen4_pool"] == "4.5"


@pytest.mark.parametrize("setting", [{"qwen4_pool": "3.0"}, {"pool_notice_closed": True}])
def test_no_advice_with_the_smaller_pool_or_after_closing_it(
    mlx_app: tuple[Any, TestClient], setting: dict[str, Any]
) -> None:
    app, client = mlx_app
    assert client.patch(f"{API}/mlx/settings", json=setting).status_code == 200
    assert advice(app, client, 4) == 0


def test_no_advice_for_other_models(mlx_app: tuple[Any, TestClient]) -> None:
    assert advice(*mlx_app, 4, QWEN) == 0


def test_the_pool_is_kept_over_a_restart_and_the_list_follows_it(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("argos.api_agents.ram_bytes", lambda: 16 * 1024**3)
    with TestClient(create_app(settings)) as client:
        assert client.get(f"{API}/mlx/settings").json()["qwen4_pool"] == "4.5"
        shown = model_state(client, QWEN4)
        assert shown["fit"] == "tight" and round(shown["peak_memory"] / 1e9, 1) == 8.9
        assert model_state(client, QWEN)["peak_memory"] == 0
        assert client.patch(f"{API}/mlx/settings", json={"qwen4_pool": "2.0"}).status_code == 422
        assert client.get(f"{API}/mlx/settings").json()["qwen4_turbo"] == "on"
        chosen = {"qwen4_pool": "3.0", "qwen4_turbo": "extreme"}
        assert client.patch(f"{API}/mlx/settings", json=chosen).status_code == 200
        shown = model_state(client, QWEN4)
        assert shown["fit"] == "ok" and round(shown["peak_memory"] / 1e9, 1) == 7.4
        # The others stay when one is changed, and all of them count.
        longest = {"qwen4_context": 64_000, "answer_tokens": 32_768}
        now = client.patch(f"{API}/mlx/settings", json=longest).json()
        assert (now["qwen4_pool"], now["qwen4_turbo"]) == ("3.0", "extreme")
        shown = model_state(client, QWEN4)
        assert shown["fit"] == "tight" and round(shown["peak_memory"] / 1e9, 1) == 8.0
        for wrong in (32_001, "64000 tokens", None):
            body = {"qwen4_context": wrong}
            assert client.patch(f"{API}/mlx/settings", json=body).status_code == 422
    app = create_app(settings)
    with TestClient(app):
        assert app.state.mlx.pool == "3.0" and app.state.mlx.turbo == "extreme"


@pytest.mark.parametrize(
    ("saved", "mode"),
    [(True, "on"), (False, "off"), ("off", "off"), ("extreme", "extreme"), ("fast", "on"),
     (None, "on"), ([], "on")],
)  # fmt: skip
def test_a_turbo_mode_saved_in_another_form_never_stops_the_settings(saved: Any, mode: str) -> None:
    kept = MlxChatConfig.model_validate({"qwen4_turbo": saved, "qwen4_pool": "3.0"})
    assert (kept.qwen4_turbo, kept.qwen4_pool) == (mode, "3.0")


def test_a_change_of_the_pool_unloads_an_idle_qwen4(mlx_app: tuple[Any, TestClient]) -> None:
    app, client = mlx_app
    runtime = app.state.mlx
    assert advice(app, client, 1) == 0
    assert runtime.model_id is not None
    client.patch(f"{API}/mlx/settings", json={"answer_tokens": 2048})
    assert runtime.model_id is not None  # the pool is the same
    client.patch(f"{API}/mlx/settings", json={"qwen4_pool": "3.0"})
    assert runtime.model_id is None
