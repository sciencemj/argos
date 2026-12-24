"""Pictures attached to chat messages: upload (checked, re-encoded, metadata dropped),
routing to an in-app model that reads them (never a cloud or network one), what the
model is given, and the in-app runtime loading the vision part for them. Fake models."""

import io
import json
from pathlib import Path
from typing import Any

import pytest
from fakes import Factory, FakeLLM, answer
from fastapi.testclient import TestClient
from PIL import Image
from test_agents import API, post, provider, set_router, space, wait_run
from test_model_location import write_model

from argos import runtime
from argos.config import Settings
from argos.main import create_app
from argos.mlx_models import CHAT_CATALOG
from argos.runtime import VISION, LLMError, MlxChatLLM, MlxLocalRuntime, Msg


def png(size: tuple[int, int] = (64, 48), exif: bool = False) -> bytes:
    picture = Image.new("RGB", size, (200, 30, 30))
    out = io.BytesIO()
    if exif:
        data = Image.Exif()
        data[0x010F] = "Camera maker"  # Make
        picture.save(out, "JPEG", exif=data)
    else:
        picture.save(out, "PNG")
    return out.getvalue()


def upload(client: TestClient, raw: bytes) -> Any:
    return client.post(f"{API}/images", content=raw, headers={"Content-Type": "image/png"})


@pytest.fixture
def app_client(settings: Settings) -> Any:
    app: Any = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield app, client


def test_a_picture_is_checked_and_kept_as_a_plain_jpeg(app_client: Any) -> None:
    _app, client = app_client
    created = upload(client, png((3000, 1500), exif=True))
    assert created.status_code == 201, created.text
    shown = client.get(f"{API}/images/{created.json()['id']}")
    assert shown.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(shown.content)) as kept:
        assert kept.format == "JPEG" and max(kept.size) == 2048
        assert not kept.getexif()  # metadata (camera, location) is not kept
    refused = upload(client, b"%PDF-1.7 not a picture")
    assert refused.status_code == 422 and refused.json()["code"] == "image_type"
    assert client.get(f"{API}/images/../../secret").status_code == 404
    assert client.get(f"{API}/images/{'0' * 32}").json()["code"] == "no_image"


def vision_folder(tmp: Path) -> str:
    folder = tmp / "vision-model"
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({"vision_config": {}}))
    return str(folder)


def test_a_turn_with_pictures_goes_to_an_in_app_model_that_reads_them(
    app_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = app_client
    folder = vision_folder(tmp_path)

    def reads(path: str) -> bool:
        return path == folder  # as if mlx-vlm were installed

    monkeypatch.setattr(runtime, "takes_images", reads)
    network = provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "pics")["id"]
    picture = upload(client, png()).json()["id"]

    refused = post(client, target, "이거 봐", images=[picture])
    assert refused.status_code == 409 and refused.json()["code"] == "images_unsupported"
    pinned = post(client, target, "이거 봐", images=[picture], provider_id=network["id"])
    assert pinned.status_code == 409
    assert client.get(f"{API}/spaces/{target}/messages").json() == []  # nothing saved
    assert post(client, target, "x", images=["f" * 32]).json()["code"] == "no_image"

    mlx = provider(client, "mlx_local", folder)
    assert mlx["images"] and not network["images"]
    reader, other = FakeLLM(answer("빨간 사각형")), FakeLLM(answer("못 봐요"))
    reader.takes_images = True  # pyright: ignore[reportAttributeAccessIssue]
    app.state.llm_factory = Factory(reader, qwen3=other)
    sent = post(client, target, "이거 봐", images=[picture])
    assert sent.status_code == 201, sent.text
    run = wait_run(client, sent.json()["run"]["id"])
    assert run["status"] == "done" and run["provider_id"] == mlx["id"]
    assert sent.json()["message"]["images"] == [picture]
    asked = [m for m in reader.calls[0] if m.role == "user"][-1]
    assert asked.pictures == [str(app.state.settings.data_dir / "images" / f"{picture}.jpg")]

    # A later turn on a model that cannot see pictures is told they were there.
    later = post(client, target, "아까 그거", provider_id=network["id"])
    wait_run(client, later.json()["run"]["id"])
    first = [m for m in other.calls[0] if m.role == "user"][0]
    assert not first.pictures and "cannot see pictures" in first.content


async def test_the_in_app_runtime_loads_the_vision_part_only_for_pictures(
    tmp_path: Path,
) -> None:
    loaded: list[str] = []
    seen: list[list[dict[str, Any]]] = []

    class Model:
        def generate(self, messages: list[dict[str, Any]], tools: Any, thinking: bool = True):
            seen.append(messages)
            yield "ok"

    def loader(model_id: str) -> Model:
        loaded.append(model_id)
        return Model()

    folder = vision_folder(tmp_path)
    llm = MlxChatLLM(MlxLocalRuntime(loader=loader), folder)
    llm.takes_images = True
    text = [Msg("user", "안녕")]
    with_picture = [Msg("user", "이거", pictures=["/p/a.jpg"])]
    async for _ in llm.stream(text, []):
        pass
    async for _ in llm.stream(with_picture, []):
        pass
    assert loaded == [folder, folder + VISION]  # one model at a time, swapped
    assert seen[1][0]["content"] == [
        {"type": "image", "path": "/p/a.jpg"},
        {"type": "text", "text": "이거"},
    ]
    llm.takes_images = False
    with pytest.raises(LLMError):
        async for _ in llm.stream(with_picture, []):
            pass


def test_the_one_in_app_connection_sends_pictures_to_a_downloaded_model_that_reads_them(
    app_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its default model may not read pictures; another downloaded one it runs does: the
    model picker shows which, and a routed turn with pictures goes there."""
    app, client = app_client
    store = app.state.mlx_models
    for key in ("phi-4-mini", "qwen3.5-2b"):
        write_model(store.model_dir(key), CHAT_CATALOG[key])
    seeing = str(store.model_dir("qwen3.5-2b"))

    def reads(path: str) -> bool:
        return path == seeing

    monkeypatch.setattr(runtime, "takes_images", reads)
    phi, qwen = CHAT_CATALOG["phi-4-mini"].repo, CHAT_CATALOG["qwen3.5-2b"].repo
    mlx = provider(client, "mlx_local", phi)
    listed = client.get(f"{API}/providers/{mlx['id']}/models").json()["models"]
    assert {m["id"]: m["images"] for m in listed} == {phi: False, qwen: True}
    set_router(client, adapter="rule")
    target = space(client, "pics")["id"]
    picture = upload(client, png()).json()["id"]
    reader = FakeLLM(answer("빨간 사각형"))
    reader.takes_images = True  # pyright: ignore[reportAttributeAccessIssue]
    app.state.llm_factory = Factory(reader)
    sent = post(client, target, "이거 봐", images=[picture])
    assert sent.status_code == 201, sent.text
    run = wait_run(client, sent.json()["run"]["id"])
    assert run["provider_id"] == mlx["id"] and run["model_id"] == qwen


def test_the_in_app_connection_says_it_reads_pictures_through_any_downloaded_model(
    app_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = app_client
    store = app.state.mlx_models
    for key in ("phi-4-mini", "qwen3.5-2b"):
        write_model(store.model_dir(key), CHAT_CATALOG[key])
    seeing = str(store.model_dir("qwen3.5-2b"))

    def reads(path: str) -> bool:
        return path == seeing

    monkeypatch.setattr(runtime, "takes_images", reads)
    mlx = provider(client, "mlx_local", CHAT_CATALOG["phi-4-mini"].repo)  # its default: no
    assert mlx["images"]
    assert [p["images"] for p in client.get(f"{API}/providers").json()] == [True]


def test_the_in_app_answer_limit_is_a_checked_setting_read_at_each_turn(
    app_client: Any, tmp_path: Path
) -> None:
    app, client = app_client
    limits: list[int] = []

    class Model:
        answer_tokens = 0

        def generate(self, messages: list[dict[str, Any]], tools: Any, thinking: bool = True):
            limits.append(self.answer_tokens)
            yield "ok"

    folder = vision_folder(tmp_path)
    mlx = provider(client, "mlx_local", folder)
    app.state.llm_factory = Factory(MlxChatLLM(MlxLocalRuntime(loader=lambda _id: Model()), folder))
    target = space(client, "limit")["id"]

    assert client.get(f"{API}/mlx/settings").json() == {"answer_tokens": 8192}
    for wrong in (1023, 32769, "lots"):
        assert client.put(f"{API}/mlx/settings", json={"answer_tokens": wrong}).status_code == 422
    wait_run(client, post(client, target, "a", provider_id=mlx["id"]).json()["run"]["id"])
    assert client.put(f"{API}/mlx/settings", json={"answer_tokens": 2048}).status_code == 200
    assert client.get(f"{API}/mlx/settings").json() == {"answer_tokens": 2048}
    wait_run(client, post(client, target, "b", provider_id=mlx["id"]).json()["run"]["id"])
    assert limits == [8192, 2048]  # the next turn, no restart
