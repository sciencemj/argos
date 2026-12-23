"""Voice: the in-app speech catalog (pinned, downloaded by the shared engine, delete refused
while downloading or selected), push-to-talk transcription held in memory only, and the
Typeless-style cleanup that only a local model may do. No MLX, network or real model: a
fake Hugging Face (httpx MockTransport), a fake speech model and a FakeLLM."""

import asyncio
import hashlib
import io
import json
import re
import threading
import time
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fakes import Factory, FakeLLM, answer
from fastapi.testclient import TestClient
from test_agents import provider
from test_mlx_embed import fake_hub
from test_os import portal

from argos import mlx_models
from argos.config import Settings
from argos.main import create_app
from argos.mlx_models import MANIFEST
from argos.mlx_voice import CATALOG, decode_wav

API = "/api/v1"
WHISPER, SENSE = "whisper-large-v3-turbo-4bit", "sensevoice-small"
FILES = {
    "config.json": b'{"model_type": "sensevoice"}',
    "am.mvn": b"<Nnet>",
    "chn_jpn_yue_eng_ko_spectok.bpe.model": b"bpe",
    "model.safetensors": b"\x00" * 4096,
    "README.md": b"# card",
}


class FakeSpeech:
    """The loader's model: hands back `text`, records the model id and audio it got."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.loaded: list[str] = []
        self.heard: list[int] = []

    def __call__(self, model_id: str) -> Any:
        self.loaded.append(model_id)
        return self

    def transcribe(self, samples: Any) -> str:
        self.heard.append(len(samples))
        return self.text


@pytest.fixture
def voice_app(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        app.state.mlx_voice.check = lambda: None  # an Apple Silicon Mac with mlx-audio
        yield app, client


def install(app: Any, key: str) -> None:
    """A verified download on disk, as the download job leaves it."""
    folder = app.state.mlx_voice.model_dir(key)
    folder.mkdir(parents=True)
    files = {"config.json": b"{}", "model.safetensors": b"weights"}
    for name, body in files.items():
        (folder / name).write_bytes(body)
    entries = [
        {"name": n, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
        for n, b in files.items()
    ]
    model = CATALOG[key]
    manifest = {"repo": model.repo, "revision": model.revision, "files": entries}
    (folder / MANIFEST).write_text(json.dumps(manifest))


def wav(seconds: float = 0.5, rate: int = 16_000, channels: int = 1) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as clip:
        clip.setnchannels(channels)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes(b"\x00\x10" * int(seconds * rate) * channels)
    return out.getvalue()


def voice(client: TestClient) -> dict[str, Any]:
    return client.get(f"{API}/voice/settings").json()


def state(client: TestClient, key: str) -> str:
    return next(m["state"] for m in voice(client)["models"] if m["key"] == key)


def wait_download(client: TestClient, key: str) -> str:
    for _ in range(500):
        if (now := state(client, key)) != "downloading":
            return now
        time.sleep(0.01)
    raise AssertionError("the download did not end")


def files_under(root: Path) -> set[Path]:
    return {p for p in root.rglob("*") if p.is_file()}


def test_catalog_is_pinned_and_keeps_sensevoice_features() -> None:
    assert set(CATALOG) == {WHISPER, "qwen3-asr-1.7b-4bit", "qwen3-asr-0.6b-4bit", SENSE}
    for model in CATALOG.values():
        assert re.fullmatch(r"[0-9a-f]{40}", model.revision), model.key
        assert model.repo.startswith("mlx-community/") and model.size > 0 and model.license
    assert mlx_models._wanted("am.mvn")  # pyright: ignore[reportPrivateUsage]


def test_wav_is_decoded_in_memory_and_other_audio_refused() -> None:
    samples = decode_wav(wav(0.25))
    assert len(samples) == 4000 and abs(samples[0] - 4096 / 32768) < 1e-6
    for bad in (b"not audio", wav(rate=44_100), wav(channels=2)):
        with pytest.raises(Exception, match="16 kHz"):
            decode_wav(bad)


def test_a_speech_model_downloads_selects_and_is_kept_while_in_use(
    voice_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = voice_app
    out = voice(client)
    assert out["model"] is None and out["polish_enabled"] is True and out["unavailable"] is None
    assert {m["state"] for m in out["models"]} == {"absent"}
    refused = client.put(f"{API}/voice/settings", json={"model": SENSE})
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_not_downloaded"

    app.state.mlx_voice.transport, seen = fake_hub(FILES)
    assert client.post(f"{API}/voice/models/{SENSE}/download").status_code == 200
    assert wait_download(client, SENSE) == "ready"
    folder = settings.data_dir / "models" / "mlx-voice" / SENSE
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [
            MANIFEST,
            "config.json",
            "am.mvn",
            "chn_jpn_yue_eng_ko_spectok.bpe.model",
            "model.safetensors",
        ]
    )
    assert all(CATALOG[SENSE].revision in url for url in seen)

    chosen = client.put(f"{API}/voice/settings", json={"model": SENSE, "polish_enabled": False})
    assert chosen.json()["model"] == SENSE and chosen.json()["polish_enabled"] is False
    assert state(client, SENSE) == "in_use"
    refused = client.delete(f"{API}/voice/models/{SENSE}")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_in_use"
    client.put(f"{API}/voice/settings", json={"model": None})
    assert client.delete(f"{API}/voice/models/{SENSE}").status_code == 200
    assert state(client, SENSE) == "absent" and not folder.exists()
    assert client.post(f"{API}/voice/models/nope/download").json()["code"] == "mlx_model"


def test_delete_is_refused_while_downloading_and_a_cancel_leaves_nothing(
    voice_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = voice_app
    store = app.state.mlx_voice
    hub, _ = fake_hub(FILES)
    streaming, hold = threading.Event(), asyncio.Event()

    async def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("model.safetensors"):
            streaming.set()
            await hold.wait()  # never set: the transfer hangs until cancelled
        return await hub.handle_async_request(request)

    store.transport = httpx2.MockTransport(handler)
    client.post(f"{API}/voice/models/{WHISPER}/download")
    assert streaming.wait(5)
    refused = client.delete(f"{API}/voice/models/{WHISPER}")
    assert refused.status_code == 409 and refused.json()["code"] == "mlx_downloading"
    job = store.jobs[WHISPER]

    async def cancel() -> None:
        app.state.supervisor.cancel(job.id)
        await asyncio.wait([job.task])

    portal(client).call(cancel)
    assert state(client, WHISPER) == "absent"
    assert list((settings.data_dir / "models" / "mlx-voice").iterdir()) == []


def test_transcribe_runs_the_selected_model_in_memory_then_polishes_locally(
    voice_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = voice_app
    url = f"{API}/voice/transcribe"
    headers = {"Content-Type": "audio/wav"}
    refused = client.post(url, content=wav(), headers=headers)
    assert refused.status_code == 409 and refused.json()["code"] == "voice_off"

    install(app, WHISPER)
    speech = FakeSpeech("음 화요일에 만나자 아니 수요일로 하자")
    app.state.mlx_voice.loader = speech
    client.put(f"{API}/voice/settings", json={"model": WHISPER, "polish_enabled": False})
    before = files_under(settings.data_dir)
    out = client.post(url, content=wav(), headers=headers).json()
    assert out == {
        "raw_text": "음 화요일에 만나자 아니 수요일로 하자",
        "text": "음 화요일에 만나자 아니 수요일로 하자",
        "polished": False,
        "polish_skipped_reason": "disabled",
    }
    assert speech.loaded == [f"asr:{app.state.mlx_voice.model_dir(WHISPER)}"]
    assert speech.heard == [8000]
    assert files_under(settings.data_dir) - before == set()  # no audio was written
    assert app.state.mlx.model_id == speech.loaded[0]  # the one shared runtime holds it

    client.put(f"{API}/voice/settings", json={"model": WHISPER, "polish_enabled": True})
    llm = FakeLLM(answer("수요일에 만나자."))
    app.state.llm_factory = Factory(llm)
    out = client.post(url, content=wav(), headers=headers).json()
    assert out["polished"] is False and out["polish_skipped_reason"] == "no_local_provider"
    provider(client, "ollama", "qwen3")
    out = client.post(url, content=wav(), headers=headers).json()
    assert out["text"] == "수요일에 만나자." and out["polished"] is True
    assert out["raw_text"] == "음 화요일에 만나자 아니 수요일로 하자"
    assert "추임새" in llm.calls[0][0].content and llm.calls[0][1].content == out["raw_text"]

    bad = client.post(url, content=b"RIFF....", headers=headers)
    assert bad.status_code == 422 and bad.json()["code"] == "voice_audio"


def test_transcribe_refuses_a_recording_over_the_cap(
    voice_app: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, client = voice_app
    monkeypatch.setattr("argos.mlx_voice.MAX_AUDIO_BYTES", 1000)
    big = client.post(
        f"{API}/voice/transcribe", content=wav(1.0), headers={"Content-Type": "audio/wav"}
    )
    assert big.status_code == 422 and big.json()["code"] == "voice_too_large"


def test_polish_never_reaches_a_cloud_model_and_drops_a_talking_answer(
    voice_app: tuple[Any, TestClient],
) -> None:
    app, client = voice_app
    url = f"{API}/voice/polish"
    llm = FakeLLM(answer("어 그니까 내일 회의"), answer("물론이죠! " * 40))
    app.state.llm_factory = Factory(llm)
    provider(client, "anthropic", "claude-opus-5-5", api_key="k")
    out = client.post(url, json={"text": "어 그니까 내일 회의"}).json()
    assert out == {
        "raw_text": "어 그니까 내일 회의",
        "text": "어 그니까 내일 회의",
        "polished": False,
        "polish_skipped_reason": "no_local_provider",
    }
    assert llm.calls == []  # nothing was sent to a cloud model
    assert client.post(url, json={"text": "  "}).json()["polish_skipped_reason"] == "empty"

    provider(client, "ollama", "qwen3")
    out = client.post(url, json={"text": "어 그니까 내일 회의"}).json()
    assert out["polished"] is True and out["text"] == "어 그니까 내일 회의"
    out = client.post(url, json={"text": "내일 회의"}).json()
    assert out["polished"] is False and out["polish_skipped_reason"] == "model_error"
    assert out["text"] == "내일 회의"
