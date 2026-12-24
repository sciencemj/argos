"""Where the in-app models live: switching, moving the downloaded models (same volume and
copied, checked, cancelled, refused), a missing folder, and v0.3 chat models adopted into
this version's folder. Fake models in temp folders only."""

import asyncio
import hashlib
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import ANY

import httpx2
import pytest
from fastapi.testclient import TestClient
from test_os import portal

from argos import api_agents, model_move
from argos.config import Settings
from argos.main import create_app
from argos.mlx_models import CHAT_CATALOG, LOCATION_FILE, MANIFEST, ModelsLocation, adopt_v03
from argos.runtime import LLMError, _mlx_load  # pyright: ignore[reportPrivateUsage]

API = "/api/v1"
QWEN, E5, WHISPER = "qwen3.5-2b", "multilingual-e5-small", "whisper-large-v3-turbo-4bit"
WEIGHTS = b"weights" * 100


@pytest.fixture
def app_client(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        for store in ("mlx_models", "mlx_embeddings", "mlx_voice"):
            getattr(app.state, store).check = lambda: None  # an Apple Silicon Mac
        yield app, client


def write_model(folder: Path, model: Any, weights: bytes = WEIGHTS) -> None:
    """A verified download on disk, as the download job leaves it."""
    folder.mkdir(parents=True)
    files = {"config.json": b"{}", "model.safetensors": weights}
    for name, body in files.items():
        (folder / name).write_bytes(body)
    entries = [
        {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
        for n, b in files.items()
    ]
    manifest = {"repo": model.repo, "revision": model.revision, "files": entries}
    (folder / MANIFEST).write_text(json.dumps(manifest))


def install_all(app: Any) -> None:
    for store, key in (("mlx_models", QWEN), ("mlx_embeddings", E5), ("mlx_voice", WHISPER)):
        downloads = getattr(app.state, store)
        write_model(downloads.model_dir(key), downloads.catalog[key])


def other_volume(_a: Path, _b: Path) -> bool:
    return False  # another drive: copied and checked, not linked


def ready(app: Any) -> list[bool]:
    return [
        app.state.mlx_models.downloaded(QWEN),
        app.state.mlx_embeddings.downloaded(E5),
        app.state.mlx_voice.downloaded(WHISPER),
    ]


def wait_move(app: Any) -> Any:
    job = app.state.models_location.moving
    for _ in range(500):
        if job.finished_at is not None:  # its status is set a moment after the task ends
            return job
        time.sleep(0.01)
    raise AssertionError("the move did not end")


def test_the_default_is_data_dir_models_and_a_switch_moves_nothing(
    app_client: tuple[Any, TestClient], settings: Settings, tmp_path_factory: pytest.TempPathFactory
) -> None:
    app, client = app_client
    install_all(app)
    shown = client.get(f"{API}/mlx/location").json()
    assert shown["path"] == str(settings.data_dir / "models") and shown["is_default"]
    assert shown["size"] > 0 and not shown["missing"]
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    switched = client.put(f"{API}/mlx/location", json={"path": str(elsewhere), "move": False})
    assert switched.status_code == 200
    assert switched.json()["path"] == str(elsewhere) and switched.json()["size"] == 0
    assert ready(app) == [False, False, False]
    assert (settings.data_dir / "models" / "mlx" / QWEN / MANIFEST).exists()  # left in place
    # The pick outlives a restart, and back to the default finds the models again.
    assert json.loads((settings.data_dir / LOCATION_FILE).read_text()) == {"path": str(elsewhere)}
    with TestClient(create_app(settings)) as again:
        assert again.get(f"{API}/mlx/location").json()["path"] == str(elsewhere)
    back = client.put(f"{API}/mlx/location", json={"path": None, "move": False})
    assert back.json()["is_default"] and not (settings.data_dir / LOCATION_FILE).exists()
    assert ready(app) == [True, True, True]


@pytest.mark.parametrize("same_volume", [True, False])
def test_moving_takes_only_the_models_and_leaves_other_files(
    app_client: tuple[Any, TestClient],
    settings: Settings,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    same_volume: bool,
) -> None:
    app, client = app_client
    if not same_volume:  # another drive: copied and checked, not linked
        monkeypatch.setattr(model_move, "_same_volume", other_volume)
    install_all(app)
    old = settings.data_dir / "models"
    (old / "notes.txt").write_text("mine")
    (old / "mlx" / QWEN / "extra.bin").write_text("mine too")  # not in the manifest
    (old / "mlx" / "lfm-old").mkdir()
    loaded: list[str] = []
    app.state.mlx.model_id, app.state.mlx._model = "loaded", object()  # pyright: ignore[reportPrivateUsage]
    app.state.mlx.unload = lambda keep_prompts=False: loaded.append("unloaded")  # type: ignore[method-assign]
    new = tmp_path_factory.mktemp("drive")
    (new / "photos.jpg").write_bytes(b"jpg")
    started = client.put(f"{API}/mlx/location", json={"path": str(new), "move": True})
    assert started.status_code == 200 and started.json()["job_id"]
    job = wait_move(app)
    assert job.status == "done", job.error
    assert job.log[-1] == "완료: 새 위치로 옮김"
    assert loaded  # nothing stayed loaded from the old place
    assert client.get(f"{API}/mlx/location").json()["path"] == str(new)
    assert ready(app) == [True, True, True]
    assert (new / "mlx" / QWEN / "model.safetensors").read_bytes() == WEIGHTS
    assert (new / "photos.jpg").read_bytes() == b"jpg"
    assert not [p for p in new.rglob(".moving-*")]
    # The old place keeps everything that was not the models' own files.
    assert (old / "notes.txt").read_text() == "mine"
    assert (old / "mlx" / QWEN / "extra.bin").read_text() == "mine too"
    assert (old / "mlx" / "lfm-old").is_dir()
    assert not (old / "mlx" / QWEN / MANIFEST).exists()
    assert not (old / "mlx-embeddings" / E5).exists()


def test_a_copy_that_does_not_check_out_leaves_the_old_place_working(
    app_client: tuple[Any, TestClient],
    settings: Settings,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, client = app_client
    monkeypatch.setattr(model_move, "_same_volume", other_volume)
    copy = model_move._copy  # pyright: ignore[reportPrivateUsage]

    def flipping(src: Path, dst: Path, stop: threading.Event, tick: Any) -> None:
        copy(src, dst, stop, tick)
        if dst.name == "model.safetensors" and "mlx-voice" in str(dst):
            dst.write_bytes(b"x" * len(WEIGHTS))  # same size, other bytes

    monkeypatch.setattr(model_move, "_copy", flipping)
    install_all(app)
    new = tmp_path_factory.mktemp("drive")
    client.put(f"{API}/mlx/location", json={"path": str(new), "move": True})
    job = wait_move(app)
    assert job.status == "failed" and "checksum" in (job.error or "")
    assert client.get(f"{API}/mlx/location").json()["is_default"]
    assert ready(app) == [True, True, True]
    assert [p.name for p in new.rglob("*") if p.is_file()] == []  # its own copies removed


def test_a_cancelled_move_leaves_the_old_place_working(
    app_client: tuple[Any, TestClient],
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, client = app_client
    monkeypatch.setattr(model_move, "_same_volume", other_volume)
    started, release = threading.Event(), threading.Event()
    copy = model_move._copy  # pyright: ignore[reportPrivateUsage]

    def slow(src: Path, dst: Path, stop: threading.Event, tick: Any) -> None:
        started.set()
        release.wait(5)
        copy(src, dst, stop, tick)

    monkeypatch.setattr(model_move, "_copy", slow)
    install_all(app)
    new = tmp_path_factory.mktemp("drive")
    client.put(f"{API}/mlx/location", json={"path": str(new), "move": True})
    assert started.wait(5)
    job = app.state.models_location.moving
    # Downloads, deletes and another change wait for the move.
    assert client.put(f"{API}/mlx/location", json={"path": None}).json()["code"] == "models_moving"
    refused = client.post(f"{API}/mlx/models/tev1-0.8b/download").json()
    assert refused["code"] == "models_moving"
    assert client.delete(f"{API}/mlx/models/{QWEN}").json()["code"] == "models_moving"
    app.state.supervisor.cancel(job.id)
    release.set()
    wait_move(app)
    assert job.status == "cancelled"
    assert client.get(f"{API}/mlx/location").json()["is_default"]
    assert ready(app) == [True, True, True]
    assert [p for p in new.rglob("*") if p.is_file()] == []


def test_unusable_folders_are_refused(
    app_client: tuple[Any, TestClient], settings: Settings, tmp_path_factory: pytest.TempPathFactory
) -> None:
    app, client = app_client

    def code(path: str | None, move: bool = False) -> str:
        return client.put(f"{API}/mlx/location", json={"path": path, "move": move}).json()["code"]

    models = settings.data_dir / "models"
    models.mkdir()
    assert code("models/elsewhere") == "models_path_relative"
    assert code(str(tmp_path_factory.getbasetemp() / "not-there")) == "models_path_missing"
    assert code(str(models)) == "models_path_same"
    inside = models / "sub"
    inside.mkdir()
    assert code(str(inside)) == "models_path_nested"
    assert code(str(settings.data_dir)) == "models_path_nested"  # around the models folder
    locked = tmp_path_factory.mktemp("locked")
    locked.chmod(0o500)
    try:
        assert code(str(locked)) == "models_path_unwritable"
    finally:
        locked.chmod(0o700)
    # A folder of a model's name that is not that same download is never overwritten.
    write_model(app.state.mlx_models.model_dir(QWEN), CHAT_CATALOG[QWEN])
    taken = tmp_path_factory.mktemp("taken")
    (taken / "mlx" / QWEN).mkdir(parents=True)
    (taken / "mlx" / QWEN / "mine.txt").write_text("keep")
    assert code(str(taken), move=True) == "models_target_exists"
    assert (taken / "mlx" / QWEN / "mine.txt").read_text() == "keep"
    assert client.get(f"{API}/mlx/location").json()["is_default"]


def test_a_change_waits_for_downloads_and_running_models(
    app_client: tuple[Any, TestClient], tmp_path_factory: pytest.TempPathFactory
) -> None:
    app, client = app_client
    new = str(tmp_path_factory.mktemp("drive"))
    supervisor = app.state.supervisor

    async def downloading() -> Any:
        return supervisor.start("모델 받기", asyncio.sleep(30), kind="download", ref=E5)

    job = portal(client).call(downloading)
    app.state.mlx_embeddings.jobs[E5] = job
    assert client.put(f"{API}/mlx/location", json={"path": new}).json()["code"] == (
        "mlx_downloading"
    )
    supervisor.cancel(job.id)

    portal(client).call(app.state.mlx.lock.acquire)  # a model call is running
    assert client.put(f"{API}/mlx/location", json={"path": new}).json()["code"] == "mlx_busy"
    portal(client).call(app.state.mlx.lock.release)
    assert client.get(f"{API}/mlx/location").json()["is_default"]


def test_a_missing_folder_is_reported_and_never_recreated(
    app_client: tuple[Any, TestClient], tmp_path_factory: pytest.TempPathFactory
) -> None:
    app, client = app_client
    drive = tmp_path_factory.mktemp("drive")
    client.put(f"{API}/mlx/location", json={"path": str(drive), "move": False})
    write_model(app.state.mlx_models.model_dir(QWEN), CHAT_CATALOG[QWEN])
    for p in sorted(drive.rglob("*"), reverse=True):
        p.unlink() if p.is_file() else p.rmdir()
    drive.rmdir()  # the drive unplugged
    shown = client.get(f"{API}/mlx/location").json()
    assert shown["missing"] and shown["path"] == str(drive)
    refused = client.post(f"{API}/mlx/models/{QWEN}/download").json()
    assert refused["code"] == "models_location_missing"
    moving = client.put(f"{API}/mlx/location", json={"path": None, "move": True}).json()
    assert moving["code"] == "models_location_missing"
    assert not drive.exists()
    # A connection naming the repo gets the missing folder (a clear error), never the Hub.
    resolved = app.state.mlx_models.resolve(CHAT_CATALOG[QWEN].repo)
    assert resolved == str(drive / "mlx" / QWEN)
    with pytest.raises(LLMError, match="connect its drive"):
        _mlx_load_or_skip(resolved)
    # Only switching back still works.
    assert client.put(f"{API}/mlx/location", json={"path": None}).json()["is_default"]


def _mlx_load_or_skip(model_id: str) -> None:
    try:
        _mlx_load(model_id)
    except LLMError as exc:
        if "not installed" in str(exc):
            pytest.skip("mlx-lm is not installed here")
        raise


def test_v03_chat_models_move_into_this_versions_folder(tmp_path: Path) -> None:
    models = tmp_path / "models"
    write_model(models / QWEN, CHAT_CATALOG[QWEN])  # v0.3: data_dir/models/<key>
    write_model(models / "tev1-0.8b", CHAT_CATALOG["tev1-0.8b"])
    write_model(models / "mlx" / "tev1-0.8b", CHAT_CATALOG["tev1-0.8b"])  # moved by hand
    (models / "qwen3.5-4b").mkdir()  # incomplete
    (models / "qwen3.5-4b" / "config.json").write_text("{}")
    (models / "retired-model").mkdir()  # no longer in the catalog
    stale = models / "phi-4-mini"
    write_model(stale, CHAT_CATALOG["phi-4-mini"])
    manifest = json.loads((stale / MANIFEST).read_text())
    (stale / MANIFEST).write_text(json.dumps({**manifest, "revision": "older"}))
    assert adopt_v03(models) == [QWEN]
    assert (models / "mlx" / QWEN / "model.safetensors").read_bytes() == WEIGHTS
    assert not (models / QWEN).exists()
    assert (models / "tev1-0.8b" / MANIFEST).exists()  # the new folder was taken: left alone
    assert (models / "qwen3.5-4b").is_dir() and (models / "retired-model").is_dir()
    assert (stale / MANIFEST).exists()
    assert adopt_v03(models) == []  # already moved: nothing to do


def test_several_downloaded_models_go_in_one_delete_unless_one_is_in_use(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    install_all(app)
    eight = QWEN + "-8bit"
    write_model(app.state.mlx_models.model_dir(eight), CHAT_CATALOG[eight])
    assert client.put(f"{API}/voice/settings", json={"model": WHISPER}).status_code == 200
    assert client.post(f"{API}/mlx/models/{QWEN}/use").status_code == 200
    listed = {m["key"]: m for m in client.get(f"{API}/mlx/downloaded").json()}
    assert {k: (m["kind"], m["used_by"]) for k, m in listed.items()} == {
        QWEN: ("chat", "connection"),
        eight: ("chat", None),
        E5: ("embeddings", None),
        WHISPER: ("voice", "voice"),
    }
    assert listed[E5]["size"] == len(WEIGHTS) + 2 + len(
        (app.state.mlx_embeddings.model_dir(E5) / MANIFEST).read_bytes()
    )

    def delete(*refs: tuple[str, str]) -> Any:
        body = {"models": [{"store": s, "key": k} for s, k in refs]}
        return client.post(f"{API}/mlx/downloaded/delete", json=body)

    refused = delete(("mlx", eight), ("mlx-voice", WHISPER))
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_in_use"
    assert app.state.mlx_models.downloaded(eight)  # nothing went
    assert delete(("mlx", "nope")).status_code == 404
    left = delete(("mlx", eight), ("mlx-embeddings", E5)).json()
    assert {m["key"] for m in left} == {QWEN, WHISPER}
    assert ready(app) == [True, False, True]
    assert not app.state.mlx_models.model_dir(eight).exists()


def _move_to(app: Any, client: TestClient, target: Path) -> Any:
    """Asks to move the models to `target`: the finished job, or the refusal's body."""
    answer = client.put(f"{API}/mlx/location", json={"path": str(target), "move": True})
    if answer.status_code != 200:
        return answer.json()
    return wait_move(app) if answer.json()["job_id"] else None


@pytest.mark.parametrize("level", ["store", "model", "case"])
def test_a_target_that_leads_back_to_the_models_never_loses_them(
    app_client: tuple[Any, TestClient],
    settings: Settings,
    tmp_path_factory: pytest.TempPathFactory,
    level: str,
) -> None:
    app, client = app_client
    install_all(app)
    old = settings.data_dir / "models"
    if level == "case":  # the same folder spelled otherwise (a case-insensitive drive)
        target = old.with_name("MODELS")
        if not target.is_dir():
            pytest.skip("this drive tells letter case apart")
    else:
        target = tmp_path_factory.mktemp("drive")
        if level == "store":  # the new place's whole catalog folder links to the old one
            (target / "mlx").symlink_to(old / "mlx")
        else:  # one model's folder links to its current copy
            (target / "mlx").mkdir()
            (target / "mlx" / QWEN).symlink_to(old / "mlx" / QWEN)
    outcome = _move_to(app, client, target)
    assert (old / "mlx" / QWEN / "model.safetensors").read_bytes() == WEIGHTS
    assert outcome == {"detail": ANY, "code": "models_path_same"}
    assert client.get(f"{API}/mlx/location").json()["is_default"]
    assert ready(app) == [True, True, True]


def test_folders_and_files_argos_did_not_make_are_never_removed(
    app_client: tuple[Any, TestClient],
    settings: Settings,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    app, client = app_client
    store = app.state.mlx_models
    mine = store.model_dir(QWEN)
    mine.mkdir(parents=True)
    (mine / "notes.txt").write_text("mine")  # a folder of the model's name, no manifest
    # Deleting the model that is not downloaded, or downloading it there, leaves it.
    client.delete(f"{API}/mlx/models/{QWEN}")
    assert (mine / "notes.txt").read_text() == "mine"
    refused = client.post(f"{API}/mlx/models/{QWEN}/download").json()
    assert refused["code"] == "models_folder_taken"
    # A download's working folder of the user's: the download stops, the folder stays.
    store.transport = httpx2.MockTransport(lambda _r: httpx2.Response(404))
    partial = store.root() / ".partial-tev1-0.8b"
    partial.mkdir()
    (partial / "keep.txt").write_text("mine")
    client.post(f"{API}/mlx/models/tev1-0.8b/download")
    for _ in range(500):
        if store.job("tev1-0.8b") is None:
            break
        time.sleep(0.01)
    assert (partial / "keep.txt").read_text() == "mine"
    # A deleted download takes only its own files: an empty folder of the user's stays.
    eight = QWEN + "-8bit"
    write_model(store.model_dir(eight), CHAT_CATALOG[eight])
    (store.model_dir(eight) / "mine").mkdir()
    client.delete(f"{API}/mlx/models/{eight}")
    assert not store.downloaded(eight) and (store.model_dir(eight) / "mine").is_dir()
    # A move's working folder of the user's at the new place stops the move and stays.
    write_model(store.model_dir("phi-4-mini"), CHAT_CATALOG["phi-4-mini"])
    target = tmp_path_factory.mktemp("drive")
    (target / "mlx" / ".moving-phi-4-mini").mkdir(parents=True)
    (target / "mlx" / ".moving-phi-4-mini" / "keep.txt").write_text("mine")
    job = _move_to(app, client, target)
    assert job.status == "failed"
    assert (target / "mlx" / ".moving-phi-4-mini" / "keep.txt").read_text() == "mine"
    assert store.downloaded("phi-4-mini") and (mine / "notes.txt").read_text() == "mine"


@pytest.mark.parametrize("trouble", ["corrupt", "unplugged"])
def test_the_old_copy_goes_only_after_the_new_one_checks_out_again(
    app_client: tuple[Any, TestClient],
    settings: Settings,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    trouble: str,
) -> None:
    app, client = app_client
    monkeypatch.setattr(model_move, "_same_volume", other_volume)
    install_all(app)
    old = settings.data_dir / "models" / "mlx" / QWEN
    target = tmp_path_factory.mktemp("drive")
    if trouble == "corrupt":  # already there with its manifest, same size, other bytes
        write_model(target / "mlx" / QWEN, CHAT_CATALOG[QWEN], b"x" * len(WEIGHTS))
        (target / "mlx" / QWEN / MANIFEST).write_bytes((old / MANIFEST).read_bytes())
    else:  # the drive unplugged (here: the copy gone) right after the switch
        switch = app.state.models_location.set

        def unplugged(path: Path) -> None:
            switch(path)
            (target / "mlx" / QWEN / "model.safetensors").unlink()

        monkeypatch.setattr(app.state.models_location, "set", unplugged)
    job = _move_to(app, client, target)
    assert (old / "model.safetensors").read_bytes() == WEIGHTS
    if trouble == "corrupt":  # never switched to
        assert job.status == "failed" and client.get(f"{API}/mlx/location").json()["is_default"]
    else:  # switched, and the old copy left for the user
        assert job.status == "done" and CHAT_CATALOG[QWEN].label in job.log[-1]


def test_a_delete_waiting_on_the_database_keeps_the_location(
    app_client: tuple[Any, TestClient],
    settings: Settings,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, client = app_client
    store = app.state.mlx_models
    eight = QWEN + "-8bit"
    write_model(store.model_dir(eight), CHAT_CATALOG[eight])
    other = tmp_path_factory.mktemp("drive")  # holds its own copy of the same model
    write_model(other / "mlx" / eight, CHAT_CATALOG[eight])
    waiting, release = threading.Event(), threading.Event()
    listed = api_agents._downloaded  # pyright: ignore[reportPrivateUsage]

    async def slow(*args: Any) -> Any:
        if not waiting.is_set():
            waiting.set()
            await asyncio.to_thread(release.wait, 5)
        return await listed(*args)

    monkeypatch.setattr(api_agents, "_downloaded", slow)
    body = {"models": [{"store": "mlx", "key": eight}]}
    deleting = threading.Thread(
        target=lambda: client.post(f"{API}/mlx/downloaded/delete", json=body)
    )
    deleting.start()
    assert waiting.wait(5)
    switched = client.put(f"{API}/mlx/location", json={"path": str(other), "move": False})
    release.set()
    deleting.join(5)
    assert (other / "mlx" / eight / "model.safetensors").read_bytes() == WEIGHTS
    assert switched.json().get("code") == "models_busy"
    assert not (settings.data_dir / "models" / "mlx" / eight).exists()


def test_an_empty_location_never_fetches_a_catalog_model_from_the_hub(
    app_client: tuple[Any, TestClient], tmp_path_factory: pytest.TempPathFactory
) -> None:
    app, client = app_client
    install_all(app)
    empty = tmp_path_factory.mktemp("empty")
    client.put(f"{API}/mlx/location", json={"path": str(empty), "move": False})
    repo = CHAT_CATALOG[QWEN].repo
    assert app.state.mlx_models.resolve(repo) == str(empty / "mlx" / QWEN)  # not the repo
    with pytest.raises(LLMError, match="download it"):
        _mlx_load_or_skip(app.state.mlx_models.resolve(repo))


def test_a_delete_never_acts_through_a_link_in_the_models_folder(
    app_client: tuple[Any, TestClient], tmp_path_factory: pytest.TempPathFactory
) -> None:
    app, client = app_client
    store = app.state.mlx_models
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    # A model folder that links to an original kept elsewhere.
    eight = QWEN + "-8bit"
    write_model(elsewhere / eight, CHAT_CATALOG[eight])
    store.root().mkdir(parents=True)
    store.model_dir(eight).symlink_to(elsewhere / eight)
    # A model folder of the user's whose manifest links to one listing its config.
    mine = store.model_dir("phi-4-mini")
    write_model(elsewhere / "phi", CHAT_CATALOG["phi-4-mini"])
    mine.mkdir()
    for name in ("config.json", "model.safetensors"):
        (mine / name).write_bytes((elsewhere / "phi" / name).read_bytes())
    (mine / MANIFEST).symlink_to(elsewhere / "phi" / MANIFEST)
    body = {"models": [{"store": "mlx", "key": k} for k in (eight, "phi-4-mini")]}
    client.post(f"{API}/mlx/downloaded/delete", json=body)
    client.delete(f"{API}/mlx/models/{eight}")
    assert (elsewhere / eight / "model.safetensors").read_bytes() == WEIGHTS
    assert (elsewhere / eight / MANIFEST).exists()
    assert (mine / "config.json").exists() and (elsewhere / "phi" / MANIFEST).exists()


def test_a_linked_working_folder_mark_never_gets_a_folder_removed(
    app_client: tuple[Any, TestClient], tmp_path_factory: pytest.TempPathFactory
) -> None:
    app, client = app_client
    store = app.state.mlx_models
    store.transport = httpx2.MockTransport(lambda _r: httpx2.Response(404))
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    (elsewhere / "any-file").write_text("x")
    partial = store.root() / ".partial-tev1-0.8b"
    partial.mkdir(parents=True)
    (partial / "keep.txt").write_text("mine")
    (partial / ".argos-scratch").symlink_to(elsewhere / "any-file")
    client.post(f"{API}/mlx/models/tev1-0.8b/download")
    for _ in range(500):
        if store.job("tev1-0.8b") is None:
            break
        time.sleep(0.01)
    assert (partial / "keep.txt").read_text() == "mine"


def test_v03_adoption_never_moves_into_a_linked_folder(tmp_path: Path) -> None:
    models, elsewhere = tmp_path / "models", tmp_path / "personal"
    write_model(models / QWEN, CHAT_CATALOG[QWEN])
    elsewhere.mkdir()
    (models / "mlx").symlink_to(elsewhere)
    assert adopt_v03(models) == []
    assert list(elsewhere.iterdir()) == [] and (models / QWEN / MANIFEST).exists()


def test_a_model_folder_with_a_linked_file_is_not_a_download_and_breaks_no_list(
    app_client: tuple[Any, TestClient], tmp_path_factory: pytest.TempPathFactory
) -> None:
    app, client = app_client
    store = app.state.mlx_models
    write_model(store.model_dir(QWEN), CHAT_CATALOG[QWEN])
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    config = store.model_dir(QWEN) / "config.json"
    (elsewhere / "config.json").write_bytes(config.read_bytes())
    config.unlink()
    config.symlink_to(elsewhere / "config.json")  # same size, reached through a link
    assert client.get(f"{API}/mlx/location").status_code == 200
    assert client.get(f"{API}/mlx/downloaded").json() == []
    assert not store.downloaded(QWEN)
    client.delete(f"{API}/mlx/models/{QWEN}")
    assert (elsewhere / "config.json").exists()


def test_the_location_file_is_never_written_through_a_link(tmp_path: Path) -> None:
    data, elsewhere = tmp_path / "data", tmp_path / "elsewhere"
    data.mkdir()
    elsewhere.mkdir()
    for name in (f".{LOCATION_FILE}.part", LOCATION_FILE):
        (elsewhere / name).write_text("mine")
        (data / name).symlink_to(elsewhere / name)
    location = ModelsLocation(data)
    location.set(elsewhere)
    assert [(elsewhere / n).read_text() for n in (f".{LOCATION_FILE}.part", LOCATION_FILE)] == [
        "mine",
        "mine",
    ]
    assert not (data / LOCATION_FILE).is_symlink()
    assert ModelsLocation(data).path == elsewhere


def test_v03_adoption_leaves_a_folder_holding_other_files(tmp_path: Path) -> None:
    models = tmp_path / "models"
    write_model(models / QWEN, CHAT_CATALOG[QWEN])
    (models / QWEN / "notes.txt").write_text("mine")
    (models / QWEN / "mine").mkdir()
    assert adopt_v03(models) == []
    assert (models / QWEN / "notes.txt").read_text() == "mine"
    assert not (models / "mlx" / QWEN).exists()


def test_macos_metadata_never_blocks_a_delete_move_or_adoption(
    app_client: tuple[Any, TestClient],
    settings: Settings,
    tmp_path_factory: pytest.TempPathFactory,
    tmp_path: Path,
) -> None:
    app, client = app_client
    store = app.state.mlx_models
    metadata = {".DS_Store": b"x", "._Icon": b"\x00\x05\x16\x07\x00\x02\x00\x00"}
    # A delete removes the whole folder, Finder's files with it.
    eight = QWEN + "-8bit"
    write_model(store.model_dir(eight), CHAT_CATALOG[eight])
    for name, header in metadata.items():
        (store.model_dir(eight) / name).write_bytes(header)
    client.delete(f"{API}/mlx/models/{eight}")
    assert not store.model_dir(eight).exists()
    # A move leaves no folder behind for them.
    write_model(store.model_dir(QWEN), CHAT_CATALOG[QWEN])
    for name, header in metadata.items():
        (store.model_dir(QWEN) / name).write_bytes(header)
    job = _move_to(app, client, tmp_path_factory.mktemp("drive"))
    assert job.status == "done" and job.log[-1] == "완료: 새 위치로 옮김"
    assert not (settings.data_dir / "models" / "mlx" / QWEN).exists()
    # A v0.3 folder opened in Finder is still adopted.
    models = tmp_path / "models"
    write_model(models / QWEN, CHAT_CATALOG[QWEN])
    for name, header in metadata.items():
        (models / QWEN / name).write_bytes(header)
    assert adopt_v03(models) == [QWEN]


def test_a_text_file_named_like_macos_metadata_is_the_users(
    app_client: tuple[Any, TestClient], tmp_path: Path
) -> None:
    """Only a real AppleDouble header makes a `._*` file metadata: a plain one stays."""
    app, client = app_client
    store = app.state.mlx_models
    eight = QWEN + "-8bit"
    write_model(store.model_dir(eight), CHAT_CATALOG[eight])
    notes = store.model_dir(eight) / "._notes.txt"
    notes.write_text("my notes")
    client.delete(f"{API}/mlx/models/{eight}")
    assert notes.read_text() == "my notes"
    models = tmp_path / "models"
    write_model(models / QWEN, CHAT_CATALOG[QWEN])
    (models / QWEN / "._notes.txt").write_text("my notes")
    assert adopt_v03(models) == []
    assert (models / QWEN / "._notes.txt").read_text() == "my notes"
