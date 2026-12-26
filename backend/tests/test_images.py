"""Pictures attached to chat messages: upload (checked, re-encoded, metadata dropped),
routing to an in-app model that reads them (never a cloud or network one), what the
model is given, and the in-app runtime loading the vision part for them. Fake models."""

import importlib.util
import io
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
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
from argos.runtime import VISION, LLMError, MlxChatLLM, MlxLocalRuntime, Msg, ToolCall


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
    weights(folder, "vision_tower.blocks.0.weight")
    return str(folder)


def weights(folder: Path, *names: str) -> None:
    header = json.dumps({"__metadata__": {}, **{n: {"dtype": "F16"} for n in names}}).encode()
    body = len(header).to_bytes(8, "little") + header + b"..."
    (folder / "model.safetensors").write_bytes(body)


def test_only_a_model_with_vision_weights_sees(tmp_path: Path) -> None:
    folder = Path(vision_folder(tmp_path))
    here = importlib.util.find_spec("mlx_vlm") is not None  # not installed off a Mac
    assert runtime.takes_images(str(folder)) is here
    weights(folder, "language_model.model.layers.0.weight")  # LFM3-1.7B: the config stayed
    assert not runtime.takes_images(str(folder))
    weights(folder, "vision_tower.blocks.0.weight")
    (folder / "config.json").write_text("{}")
    assert not runtime.takes_images(str(folder))
    (folder / "config.json").write_text(json.dumps({"vision_config": {}}))
    (folder / "model.safetensors").write_bytes(b"\xff" * 64)
    assert not runtime.takes_images(str(folder))
    # Qwen4: another program reads it, which is not installed off a Mac either.
    weights(folder, "model.visual.blocks.0.attn.proj.weight")
    (folder / "experts.bin").touch()
    here = importlib.util.find_spec("dotori") is not None
    assert runtime.takes_images(str(folder)) is here


async def test_a_screenshot_goes_into_its_tool_result_and_the_vision_part_stays(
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
    result = Msg("tool", '{"url": 1}', tool_call_id="1", images=["anBn"])
    asked = [Msg("user", "봐"), Msg("assistant", "", [ToolCall("1", "look", {})]), result]
    async for _ in llm.stream(asked, []):
        pass
    async for _ in llm.stream([*asked[:2], replace(result, images=[])], []):
        pass
    assert seen[0][-1]["role"] == "tool" and len(seen[0]) == 3
    assert seen[0][-1]["content"] == [
        {"type": "text", "text": '{"url": 1}'},
        {"type": "image", "path": "data:image/jpeg;base64,anBn"},
    ]
    assert seen[1][-1]["content"] == '{"url": 1}'
    assert loaded == [folder + VISION]  # the next text step does not load it again


def module(monkeypatch: pytest.MonkeyPatch, **names: Any) -> None:
    """Whatever the runtime imports by name is this."""

    def load(_name: str) -> Any:
        return SimpleNamespace(**names)

    monkeypatch.setattr(runtime.importlib, "import_module", load)


def test_text_before_a_picture_comes_from_what_was_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    class Ids(list[list[int]]):
        def __getitem__(self, at: Any) -> Any:
            if isinstance(at, tuple):
                return [row[at[1]] for row in list(self)]

            def tolist() -> list[int]:
                return [*super(Ids, self).__getitem__(at)]

            return SimpleNamespace(tolist=tolist)

    def prepare(*_: Any, **given: Any) -> dict[str, Any]:
        assert given["images"] == ["data:x"] and given["prompts"] == "p"
        return {"input_ids": Ids([[5, 6, 7, 9, 9, 8]]), "pixel_values": "px", "image_grid_thw": "g"}

    def positions(ids: Any, grid: str) -> tuple[str, str]:
        return f"{len(ids[0].tolist())} places, {grid}", "deltas"

    def kept(tokens: list[int]) -> tuple[list[Any], int]:
        assert tokens == [5, 6, 7]  # nothing of the picture: its tokens name any picture
        return ["cache"], 2

    module(monkeypatch, prepare_inputs=prepare)
    model = SimpleNamespace(
        config=SimpleNamespace(image_token_index=9),
        language_model=SimpleNamespace(get_rope_index=positions),
    )
    assert runtime.after_kept(model, None, "p", ["data:x"], kept) == {
        "input_ids": [[7, 9, 9, 8]],
        "pixel_values": "px",
        "image_grid_thw": "g",
        "prompt_cache": ["cache"],
        "position_ids": "6 places, g",  # of the whole prompt, also of what is not read again
        "rope_deltas": "deltas",
    }


def test_text_after_a_picture_forgets_its_positions(monkeypatch: pytest.MonkeyPatch) -> None:
    def zeros(shape: tuple[int, int]) -> tuple[str, tuple[int, int]]:
        return "zeros", shape

    module(monkeypatch, zeros=zeros)
    qwen = SimpleNamespace(layers=[], _position_ids="a picture's", _rope_deltas="a picture's")
    runtime._TextModel(qwen).plain_positions()  # pyright: ignore[reportPrivateUsage]
    assert qwen._position_ids is None and qwen._rope_deltas == ("zeros", (1, 1))
    other = SimpleNamespace(layers=[])
    runtime._TextModel(other).plain_positions()  # pyright: ignore[reportPrivateUsage]
    assert not hasattr(other, "_rope_deltas")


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

    assert client.get(f"{API}/mlx/settings").json() == {
        "answer_tokens": 8192,
        "stop_repeats": True,
        "qwen4_pool": "4.5",
        "qwen4_context": 32_000,
        "pool_notice_closed": False,
        "qwen4_turbo": False,
        "qwen4_thoughts": True,
    }
    for wrong in (1023, 32769, "lots"):
        assert client.patch(f"{API}/mlx/settings", json={"answer_tokens": wrong}).status_code == 422
    wait_run(client, post(client, target, "a", provider_id=mlx["id"]).json()["run"]["id"])
    assert client.patch(f"{API}/mlx/settings", json={"answer_tokens": 2048}).status_code == 200
    assert client.get(f"{API}/mlx/settings").json()["answer_tokens"] == 2048
    wait_run(client, post(client, target, "b", provider_id=mlx["id"]).json()["run"]["id"])
    assert limits == [8192, 2048]  # the next turn, no restart
