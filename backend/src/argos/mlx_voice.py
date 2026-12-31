"""In-app MLX speech recognition for the command bar's push-to-talk: a curated catalog,
downloaded by the shared engine (mlx_models.py), transcribed on the shared MLX runtime.

- Audio: the browser sends 16 kHz mono 16-bit PCM WAV. It is decoded in memory and
  never written to disk; nothing of it is kept after the call.
- Running: `MlxVoiceModels.transcribe` loads the model through `MlxLocalRuntime.run` (one
  model in memory for chat, router, embeddings and speech, one call at a time, unloaded
  after the idle time).

`mlx_audio` is installed only on Apple Silicon Macs (a platform marker) and imported only
when a model loads: elsewhere `unavailable()` says why and the browser's own speech
recognition stays the fallback."""

import importlib
import io
import wave
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2

from argos import i18n, mlx_models, services
from argos.config import Settings
from argos.i18n import t
from argos.mlx_models import Entry, MlxDownloads, ModelsLocation, Unavailable
from argos.runtime import LLMError, MlxLocalRuntime
from argos.supervisor import JobSupervisor

FOLDER = "mlx-voice"
SETTING = "voice"
RATE = 16_000
MAX_AUDIO_BYTES = 25 * 1024 * 1024  # ~13 minutes of 16 kHz mono 16-bit audio

# Sizes: the files `wanted` keeps at the pinned revision (Hugging Face API, 2026-12-13).
# All four load through mlx-audio's speech-to-text models (model_type in their config).
CATALOG: dict[str, Entry] = {
    m.key: m
    for m in (
        # The "-asr-" conversion: mlx-audio's Whisper needs the Hugging Face processor
        # files, which mlx-community/whisper-large-v3-turbo-4bit leaves out.
        Entry(
            key="whisper-large-v3-turbo-4bit",
            label="Whisper large-v3-turbo",
            repo="mlx-community/whisper-large-v3-turbo-asr-4bit",
            revision="321a6ead9f6e0646bc8188a54d2a470e275c6b76",
            size=468_149_658,
            license="MIT",
            note=lambda: t(
                "한국어·한영 혼용 정확도가 가장 좋아요 (추천)",
                "The most accurate for Korean, also mixed with English (recommended)",
            ),
        ),
        Entry(
            key="qwen3-asr-1.7b-4bit",
            label="Qwen3-ASR-1.7B",
            repo="mlx-community/Qwen3-ASR-1.7B-4bit",
            revision="78a389c776a5483b2d0d4ea5494e11012e0d6159",
            size=1_607_630_579,
            license="Apache-2.0",
            note=lambda: t(
                "최신 다국어 모델이고 아주 정확해요. 메모리를 더 써요",
                "The latest multilingual model, very accurate. Uses more memory",
            ),
        ),
        Entry(
            key="qwen3-asr-0.6b-4bit",
            label="Qwen3-ASR-0.6B",
            repo="mlx-community/Qwen3-ASR-0.6B-4bit",
            revision="313d850181767edf09f00a9c289becca70e58cd0",
            size=712_778_752,
            license="Apache-2.0",
            note=lambda: t(
                "아주 가볍고 빠른 다국어 모델이에요", "Multilingual, very light and fast"
            ),
        ),
        # No 4-bit SenseVoice is published; the full model is still the fastest here.
        Entry(
            key="sensevoice-small",
            label="SenseVoice Small",
            repo="mlx-community/SenseVoiceSmall",
            revision="8ddd966bd96243cff196422f81f0c5d955814792",
            size=936_489_185,
            license="FunASR Model License",
            note=lambda: t(
                "한 번에 받아써서 아주 빨라요 (한·중·영·일)",
                "Transcribes in one pass, so very fast (Korean, Chinese, English, Japanese)",
            ),
        ),
    )
}


def unavailable() -> Unavailable | None:
    """Why in-app speech recognition cannot run here, or None."""
    return mlx_models.unavailable("mlx_audio")


def decode_wav(body: bytes) -> array[float]:
    """16 kHz mono 16-bit PCM WAV → samples in [-1, 1]; anything else is refused."""
    try:
        with wave.open(io.BytesIO(body)) as clip:
            shape = (clip.getnchannels(), clip.getsampwidth(), clip.getframerate())
            frames = clip.readframes(clip.getnframes())
    except (wave.Error, EOFError) as exc:
        raise services.InvalidError("send 16 kHz mono 16-bit WAV", "voice_audio") from exc
    if shape != (1, 2, RATE):
        raise services.InvalidError("send 16 kHz mono 16-bit WAV", "voice_audio")
    pcm = array("h", frames[: len(frames) // 2 * 2])  # WAV and Apple Silicon: little-endian
    return array("f", (s / 32768 for s in pcm))


def _load(model_id: str) -> Any:
    """mlx-audio's documented speech-to-text API (stt.utils.load_model, model.generate)."""
    try:
        stt: Any = importlib.import_module("mlx_audio.stt.utils")
        np: Any = importlib.import_module("numpy")
    except ImportError as exc:
        raise LLMError("mlx-audio is not installed (uv sync on an Apple Silicon Mac)") from exc
    model = stt.load_model(Path(model_id.removeprefix("asr:")))

    class _Loaded:
        def transcribe(self, samples: array[float]) -> str:
            out = model.generate(np.asarray(samples, dtype=np.float32), language=i18n.language())
            return str(out.text).strip()

    return _Loaded()


class MlxVoiceModels(MlxDownloads[Entry]):
    """The speech catalog's downloads and transcription. Tests swap `check` (MLX
    availability) and `loader` (the model) and give `transport`."""

    def __init__(
        self,
        settings: Settings,
        supervisor: JobSupervisor,
        runtime: MlxLocalRuntime,
        transport: httpx2.AsyncBaseTransport | None = None,
        location: ModelsLocation | None = None,
    ) -> None:
        super().__init__(
            settings, supervisor, runtime, CATALOG, FOLDER, unavailable, transport, location
        )
        self.loader: Callable[[str], Any] = _load

    def runtime_id(self, path: Path) -> str:
        return f"asr:{path}"  # never equal to a chat or embedding model's id

    async def transcribe(self, key: str, samples: array[float]) -> str:
        def work(loaded: Any) -> str:
            return loaded.transcribe(samples)

        return await self.runtime.run(
            self.runtime_id(self.model_dir(key)), work, loader=self.loader
        )
