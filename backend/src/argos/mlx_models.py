"""In-app MLX models: the shared download engine (embeddings in mlx_embed.py, chat and
router models here) and the curated chat/router catalog.

- Download: a "모델 받기" JobSupervisor job (kind `download`, cancellable, progress in
  /activity). Files of a pinned revision only, weights checked against their published
  SHA-256, gathered in a hidden partial folder and renamed into place when complete; the
  folder counts as downloaded only with its manifest (written last) and every file at its
  verified size. Only catalog models can be downloaded. At most 1.25x the model's size is
  ever received, counted on the bytes themselves (a listing may leave sizes out).
- Running: chat and router models load through `MlxLocalRuntime` (one model in memory,
  one call at a time). A downloaded catalog repo resolves to its folder (`resolve`), so a
  `mlx_local` connection naming the repo runs the verified local copy.
- Location: every catalog (chat/router `mlx`, `mlx-embeddings`, `mlx-voice`) lives in one
  folder, `data_dir/models` unless the user picked another one in Settings
  (`ModelsLocation`; moving the models there: model_move.py).

`mlx_lm` is installed only on Apple Silicon Macs (a platform marker) and imported only
when a model loads: elsewhere `chat_unavailable()` says why."""

import asyncio
import contextlib
import hashlib
import importlib.util
import json
import logging
import os
import platform
import shutil
import stat
import sys
import uuid
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, cast

import httpx2

from argos import services
from argos.config import Settings
from argos.files import replace_with, write_new
from argos.i18n import t
from argos.runtime import (
    ANSWER_TOKENS,
    CONTEXT,
    EXPERTS,
    GREEDY,
    MATRICES,
    POOL,
    THINK_TOKENS_MOST,
    VISION,
    LLMError,
    MlxLocalRuntime,
    Pool,
    Sampling,
    takes_images,
)
from argos.schemas import MlxChatConfig
from argos.supervisor import Job, JobSupervisor

log = logging.getLogger(__name__)

Unavailable = Literal["mlx_platform", "mlx_missing"]
State = Literal["absent", "downloading", "ready"]
Role = Literal["chat", "router"]

# Weights, configs, tokenizer and feature normalisation (SenseVoice's am.mvn): never code
# (some repos ship modeling_*.py), README or licences.
WEIGHTS = (".safetensors", EXPERTS)
WANTED_SUFFIXES = (*WEIGHTS, ".json", ".jinja", ".txt", ".model", ".tiktoken", ".mvn")
# Seconds before a broken download goes on from where it broke, starting over whenever some
# of it came; about a minute, for a Mac that wakes up without its network.
RETRY_WAITS = (1, 2, 4, 8, 16, 32)
MANIFEST = "argos-manifest.json"
# Marks a hidden working folder (`.partial-<key>`, `.moving-<key>`) as made by Argos.
SCRATCH_MARK = ".argos-scratch"
LOCATION_FILE = "models-location.json"


@dataclass(frozen=True)
class RemoteFile:
    name: str
    size: int
    sha256: str | None  # Git LFS files (the weights) publish one


@dataclass(frozen=True)
class Extra:
    """A file of a model that came out later, in a revision of its own. New downloads have
    it; a copy without it is complete, and may get it alone."""

    repo: str
    revision: str
    file: RemoteFile


class Wording:
    """A text of a catalog entry, given as it is or as `lambda: t(ko, en)`: read in the
    app's language of that moment, not the one at import."""

    def __set_name__(self, owner: type, name: str) -> None:
        self.name = name

    def __get__(self, entry: "Entry | None", owner: type) -> str:
        text = vars(entry)[self.name] if entry else ""  # no entry: the field's default
        return text if isinstance(text, str) else text()

    def __set__(self, entry: "Entry", text: str | Callable[[], str]) -> None:
        vars(entry)[self.name] = text


@dataclass(frozen=True, kw_only=True)
class Entry:
    key: str
    label: Wording = Wording()
    repo: str
    revision: str  # a commit: the files and hashes checked are exactly these
    size: int  # bytes of the files kept (disk check, progress, byte cap)
    license: Wording = Wording()
    note: Wording = Wording()
    extra: Extra | None = None  # counted in `size`


@dataclass(frozen=True)
class ChatModel(Entry):
    # chat: a connection that answers; router: Tev1, picks one labelled option per question.
    role: Role
    # One model in several quantizations: the entries sharing `family` (its display name;
    # empty: the label) are its variants, listed from lowest to highest quality.
    family: str = ""
    variant: Wording = Wording()  # "4비트", ...
    quality: Wording = Wording()  # a short note on what the variant gives up or gains
    # Loaded and answered in a real run here; the others share a verified variant's
    # architecture and plain affine quantization but were not run (memory limits).
    verified: bool = True
    # Its repository holds vision weights (read from the files of the revision, not taken
    # from the model family: the Ornith builds and LFM3-1.7B have none).
    vision: bool = False
    # Bytes it takes while it runs, for one that does not hold all its weights in memory.
    memory: int = 0
    # Thinks in a chat turn unless the composer turns it off. Side calls never do.
    thinks: bool = False


def peak_memory(pool: Pool, context: int, answer: int) -> int:
    """Bytes the whole server takes at most with Qwen4, calculated and not measured
    (experiments/qwen4/README.md): the engine beside its pool, the rest of Argos, the recurrent
    layers at four marks and in the answer, and 11.5 KB for each token of the prompt, the
    thoughts and the answer."""
    fixed = float(pool) + 2.6 + 0.5 + 0.4 + 5 * 0.064
    return round(fixed * 1e9 + 11_500 * (context + THINK_TOKENS_MOST + answer))


@dataclass(frozen=True)
class Advice:
    """A maker's recommended sampling; what it does not tell apart is left out."""

    text: Sampling
    thinking: Sampling | None = None
    pictures: Sampling | None = None
    thinking_pictures: Sampling | None = None

    def pick(self, thinking: bool, pictures: bool) -> Sampling:
        text = self.thinking if thinking else None
        shown = self.thinking_pictures if thinking else self.pictures
        return (shown if pictures else None) or text or self.text


# By `family`, as the maker's model card gives it (read 2026-12-24) unless noted. Separate values
# for math or precise coding are left out: Argos does not know what a question is about.
ADVICE: dict[str, Advice] = {
    # https://huggingface.co/Qwen/Qwen3.5-2B, but without thinking 0.6 for 1.0 and no presence
    # penalty (2.0; pictures 1.5): it broke tool calls (experiments/qwen-sampling.md).
    "Qwen3.5-2B": Advice(
        Sampling(0.6, 1.0, 20),
        thinking=Sampling(1.0, 0.95, 20, presence_penalty=1.5),
        pictures=Sampling(0.7, 0.8, 20),
        thinking_pictures=Sampling(0.6, 0.95, 20),
    ),
    # https://huggingface.co/Qwen/Qwen3.5-4B ("general tasks"), without the penalty (1.5) as above
    "Qwen3.5-4B": Advice(
        Sampling(0.7, 0.8, 20),
        thinking=Sampling(1.0, 0.95, 20, presence_penalty=1.5),
    ),
    # https://huggingface.co/ornith-ai/Ornith-1.5-9B ("general tasks")
    "Ornith 1.5 9B": Advice(Sampling(1.0, 0.95, 20, presence_penalty=1.5)),
    # https://huggingface.co/google/gemma-4-12B-it ("across all use cases")
    "Gemma 4 12B": Advice(Sampling(1.0, 0.95, 64)),
    # https://huggingface.co/Qwen/Qwen4-35B-A3B
    "Qwen4-35B-A3B": Advice(
        Sampling(0.7, 0.8, 20, presence_penalty=1.5), thinking=Sampling(1.0, 0.95, 20)
    ),
    # https://huggingface.co/microsoft/Phi-4-mini-instruct: no advice, both examples use 0
    "Phi-4-mini-instruct": Advice(GREEDY),
    # https://huggingface.co/LiquidAI/LFM3-1.7B ("general": chat, tool use, agents, coding)
    "LFM3-1.7B": Advice(Sampling(0.1, top_k=50, repetition_penalty=1.1)),
    # https://huggingface.co/LiquidAI/LFM3-VL-2B
    "LFM3-VL-2B": Advice(Sampling(0.1, top_k=50, repetition_penalty=1.1)),
}


def advised(config: Path | None) -> Sampling:
    """From a model's own generation_config.json; without one, temperature 1 alone."""
    try:
        raw: Any = json.loads(config.read_text()) if config else {}
    except (OSError, ValueError):
        raw = {}
    given = cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
    if given.get("do_sample") is False:
        return GREEDY
    names = ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "repetition_penalty")
    values = {n: given[n] for n in names if type(given.get(n)) in (int, float)}
    return Sampling(**values)


def four_bit() -> str:
    return t("4비트", "4-bit")


def eight_bit() -> str:
    return t("8비트", "8-bit")


def light() -> str:
    return t("가볍고 빨라요", "Light and fast")


def close() -> str:
    return t(
        "원본에 가까운 품질, 그만큼 크고 느려요", "Close to the original, but larger and slower"
    )


# Sizes: the files `wanted` keeps at the pinned revision (Hugging Face API,
# 2026-12-01; Qwen3.5-4B and Phi-4-mini 2026-12-12;
# Gemma 4 12B and Ornith 1.5 9B 2026-12-24).
# LFM3 (pinned at the revision v0.3 downloaded, so those copies count) and LFM3-VL:
# no mlx-lm release reads them, so their weights load through mlx-vlm (runtime.py).
# LFM3-VL-2B 2026-12-24; the other quantizations (`variant`) 2026-12-24.
CHAT_CATALOG: dict[str, ChatModel] = {
    m.key: m
    for m in (
        ChatModel(
            key="qwen3.5-2b",
            label="Qwen3.5-2B",
            repo="mlx-community/Qwen3.5-2B-4bit",
            revision="674aaa7240b91e8012fcad5d791b7dfe5ba90207",
            size=1_749_079_691,
            license="Apache-2.0",
            note=lambda: t(
                "한국어로 대화하고 도구를 쓰고 사진도 읽어요. 메모리가 적은 Mac에서도 가벼워요",
                "Korean chat, tool calls and pictures. Light enough for Macs with little memory",
            ),
            role="chat",
            family="Qwen3.5-2B",
            variant=four_bit,
            quality=light,
            vision=True,
        ),
        ChatModel(
            key="qwen3.5-2b-8bit",
            label=lambda: t("Qwen3.5-2B 8비트", "Qwen3.5-2B 8-bit"),
            repo="mlx-community/Qwen3.5-2B-8bit",
            revision="562fb8ea19bbe7565a3ddf5b7d49899ea2c88d2b",
            size=2_689_718_309,
            license="Apache-2.0",
            note=lambda: t(
                "한국어로 대화하고 도구를 쓰고 사진도 읽어요. 메모리가 적은 Mac에서도 가벼워요",
                "Korean chat, tool calls and pictures. Light enough for Macs with little memory",
            ),
            role="chat",
            family="Qwen3.5-2B",
            variant=eight_bit,
            quality=close,
            verified=False,
            vision=True,
        ),
        ChatModel(
            key="qwen3.5-4b",
            label="Qwen3.5-4B",
            repo="mlx-community/Qwen3.5-4B-MLX-4bit",
            revision="32f3e8ecf65426fc3306969496342d504bfa13f3",
            size=3_061_129_077,
            license="Apache-2.0",
            note=lambda: t(
                "한국어로 대화하고 도구를 쓰고 사진도 읽어요. 2B보다 정확해요 (추천)",
                "Korean chat, tool calls and pictures. More accurate than 2B (recommended)",
            ),
            role="chat",
            family="Qwen3.5-4B",
            variant=four_bit,
            quality=light,
            vision=True,
        ),
        ChatModel(
            key="qwen3.5-4b-8bit",
            label=lambda: t("Qwen3.5-4B 8비트", "Qwen3.5-4B 8-bit"),
            repo="mlx-community/Qwen3.5-4B-8bit",
            revision="1704583a86670ba531b7f2c92530a2f725cfd45b",
            size=5_163_524_489,
            license="Apache-2.0",
            note=lambda: t(
                "한국어로 대화하고 도구를 쓰고 사진도 읽어요. 2B보다 정확해요 (추천)",
                "Korean chat, tool calls and pictures. More accurate than 2B (recommended)",
            ),
            role="chat",
            family="Qwen3.5-4B",
            variant=eight_bit,
            quality=close,
            verified=False,
            vision=True,
        ),
        # Ornith's own MLX copies (Qwen3.5 architecture, plain affine quantization); its
        # 6-bit copy is left out like the others'. 9B: not run here (memory limits).
        ChatModel(
            key="ornith-1.5-9b",
            label="Ornith 1.5 9B",
            repo="ornith-ai/Ornith-1.5-9B-MLX-4bit",
            revision="a48173b246ac705be75c05bedf1a0666db522d53",
            size=5_058_243_519,
            license=lambda: t(
                "원본 MIT · MLX판 별도 표기 없음", "Original: MIT · MLX version: not stated"
            ),
            note=lambda: t(
                "Qwen3.5 기반, 도구 호출과 생각 켜기·끄기를 지원하는 대화 템플릿",
                "Based on Qwen3.5, with a chat template for tool calls and thinking on or off",
            ),
            role="chat",
            family="Ornith 1.5 9B",
            variant=four_bit,
            quality=light,
            verified=False,
        ),
        ChatModel(
            key="ornith-1.5-9b-8bit",
            label=lambda: t("Ornith 1.5 9B 8비트", "Ornith 1.5 9B 8-bit"),
            repo="ornith-ai/Ornith-1.5-9B-MLX-8bit",
            revision="b4b70543d60c81e7c418a001b74cd4352212bd44",
            size=9_534_628_340,
            license=lambda: t(
                "원본 MIT · MLX판 별도 표기 없음", "Original: MIT · MLX version: not stated"
            ),
            note=lambda: t(
                "Qwen3.5 기반, 도구 호출과 생각 켜기·끄기를 지원하는 대화 템플릿",
                "Based on Qwen3.5, with a chat template for tool calls and thinking on or off",
            ),
            role="chat",
            family="Ornith 1.5 9B",
            variant=eight_bit,
            quality=close,
            verified=False,
        ),
        ChatModel(
            key="gemma-4-12b-4bit",
            label=lambda: t("Gemma 4 12B 4비트", "Gemma 4 12B 4-bit"),
            repo="mlx-community/gemma-4-12B-it-4bit",
            revision="73bcf09092aa277861d5a191b989b666f7f32e8f",
            size=6_773_371_194,
            license="Apache-2.0",
            note=lambda: t(
                "가장 똑똑하지만 커요. 사진도 읽어요", "The smartest, but large. Reads pictures too"
            ),
            role="chat",
            family="Gemma 4 12B",
            variant=four_bit,
            quality=lambda: t(
                "가장 작은 판, QAT 판보다 답이 조금 거칠어요",
                "The smallest version. Its answers are a little rougher than the QAT version's",
            ),
            verified=False,
            vision=True,
        ),
        # Mixed 4/8-bit copy: the plain 4-bit one is 11 GB (the QAT source keeps more
        # layers wide), too much for a 16 GB Mac.
        ChatModel(
            key="gemma-4-12b",
            label="Gemma 4 12B (QAT)",
            repo="mlx-community/gemma-4-12B-it-qat-OptiQ-4bit",
            revision="5fbb5d97b1219b5e12735cc0e865bae1dd8e8fce",
            size=9_036_397_453,
            license="Apache-2.0",
            note=lambda: t(
                "가장 똑똑하지만 커요. 사진도 읽어요", "The smartest, but large. Reads pictures too"
            ),
            role="chat",
            family="Gemma 4 12B",
            variant=lambda: t("QAT 4비트 (혼합)", "QAT 4-bit (mixed)"),
            quality=lambda: t(
                "4비트에 맞춰 학습한 판, 대부분 층은 4비트·일부는 8비트",
                "Trained for 4-bit. Most layers are 4-bit, some are 8-bit",
            ),
            vision=True,
        ),
        ChatModel(
            key="gemma-4-12b-8bit",
            label=lambda: t("Gemma 4 12B 8비트", "Gemma 4 12B 8-bit"),
            repo="mlx-community/gemma-4-12B-it-8bit",
            revision="200bb6db075e137a4deb08838865ac4ddb86292e",
            size=12_748_534_397,
            license="Apache-2.0",
            note=lambda: t(
                "가장 똑똑하지만 커요. 사진도 읽어요", "The smartest, but large. Reads pictures too"
            ),
            role="chat",
            family="Gemma 4 12B",
            variant=eight_bit,
            quality=close,
            verified=False,
            vision=True,
        ),
        # Runs in its own engine (dotori). `size` counts its vision weights (read only while it
        # looks at a picture) and draft weights; `memory`: with the longest prompt it is given
        # (context_window.MLX_PROMPT).
        ChatModel(
            key="qwen4-35b",
            label="Qwen4-35B-A3B",
            # Its name when it came out (Hugging Face leads on to the new one): connections and
            # the manifests of downloads have it.
            repo="sciencemj/Qwen4-35B-A3B-4bit-on-ssd",
            revision="c17e8bf3afde8bd1135e4bdd6c086b6d8e8a506c",
            size=32_662_624_429 + 1_606_396_624,
            extra=Extra(
                repo="sciencemj/Qwen4-35B-A3B-4bit-dotori-16GB-Mac",
                revision="4d2ed1d574d410220e85194270a5897f4a0c6a36",
                file=RemoteFile(
                    MATRICES,
                    1_606_396_624,
                    "e7a395b4c33857513f83e6e6d5bcbcf8d4ca25b0e45e6652982a933c7a10dacb",
                ),
            ),
            memory=peak_memory(POOL, CONTEXT, ANSWER_TOKENS),
            thinks=True,
            license="Apache-2.0",
            note=lambda: t(
                "큰 모델(35B)이지만 일부만 메모리에 올리고, 답하는 동안 나머지를 SSD에서 "
                "불러와요. 사진도 읽어요",
                "A large model (35B) that keeps only part of itself in memory and loads the "
                "rest from the SSD while it answers. Reads pictures too",
            ),
            role="chat",
            family="Qwen4-35B-A3B",
            variant=four_bit,
            quality=lambda: t(
                "큰 모델이라 받는 데 오래 걸려요", "A large model, so the download takes a while"
            ),
            vision=True,
        ),
        ChatModel(
            key="phi-4-mini",
            label="Phi-4-mini-instruct",
            repo="mlx-community/Phi-4-mini-instruct-4bit",
            revision="ac1c269cb4222a4e136a3d09edad301056c1f36a",
            size=2_179_993_199,
            license="MIT",
            note=lambda: t(
                "작은 크기로 추론·코딩에 강한 대화 모델 (영어 위주)",
                "A small chat model, strong at reasoning and coding (mostly English)",
            ),
            role="chat",
            family="Phi-4-mini-instruct",
            variant=four_bit,
            quality=light,
        ),
        ChatModel(
            key="phi-4-mini-8bit",
            label=lambda: t("Phi-4-mini-instruct 8비트", "Phi-4-mini-instruct 8-bit"),
            repo="mlx-community/Phi-4-mini-instruct-8bit",
            revision="93b273a5497a4fcdcfb7ac00143565506b4f72e4",
            size=4_097_904_475,
            license="MIT",
            note=lambda: t(
                "작은 크기로 추론·코딩에 강한 대화 모델 (영어 위주)",
                "A small chat model, strong at reasoning and coding (mostly English)",
            ),
            role="chat",
            family="Phi-4-mini-instruct",
            variant=eight_bit,
            quality=close,
            verified=False,
        ),
        ChatModel(
            key="lfm3-1.7b",
            label="LFM3-1.7B",
            repo="LiquidAI/LFM3-1.7B-MLX-4bit",
            revision="91f34088d6946482cbcae11b85d4657093618c34",
            size=991_059_565,
            license="LFM Open License v1.0",
            note=lambda: t(
                "작고 빠른 대화·도구 호출 모델, 메모리가 적은 Mac에 알맞아요",
                "A small, fast model for chat and tool calls. Suits Macs with little memory",
            ),
            role="chat",
            family="LFM3-1.7B",
            variant=four_bit,
            quality=light,
        ),
        ChatModel(
            key="lfm3-1.7b-8bit",
            label=lambda: t("LFM3-1.7B 8비트", "LFM3-1.7B 8-bit"),
            repo="LiquidAI/LFM3-1.7B-MLX-8bit",
            revision="a796259df26f811fd81532417a069dff105a47bd",
            size=1_855_267_319,
            license="LFM Open License v1.0",
            note=lambda: t(
                "작고 빠른 대화·도구 호출 모델, 메모리가 적은 Mac에 알맞아요",
                "A small, fast model for chat and tool calls. Suits Macs with little memory",
            ),
            role="chat",
            family="LFM3-1.7B",
            variant=eight_bit,
            quality=close,
            verified=False,
        ),
        ChatModel(
            key="lfm3-vl-2b",
            label="LFM3-VL-2B",
            repo="LiquidAI/LFM3-VL-2B-MLX-4bit",
            revision="831b59a48ce5185dd1bb3b88bc9ed96df2ec5f7d",
            size=1_608_948_866,
            license="LFM Open License v1.0",
            note=lambda: t(
                "사진도 읽는 작은 모델이에요 (사진과 함께면 도구 호출은 잘 못해요)",
                "A small model that reads pictures too (but is poor at tool calls alongside them)",
            ),
            role="chat",
            family="LFM3-VL-2B",
            variant=four_bit,
            quality=light,
            vision=True,
        ),
        ChatModel(
            key="lfm3-vl-2b-8bit",
            label=lambda: t("LFM3-VL-2B 8비트", "LFM3-VL-2B 8-bit"),
            repo="LiquidAI/LFM3-VL-2B-MLX-8bit",
            revision="6f87926d335c4f28198685a25df40c88601f0e50",
            size=2_234_057_652,
            license="LFM Open License v1.0",
            note=lambda: t(
                "사진도 읽는 작은 모델이에요 (사진과 함께면 도구 호출은 잘 못해요)",
                "A small model that reads pictures too (but is poor at tool calls alongside them)",
            ),
            role="chat",
            family="LFM3-VL-2B",
            variant=eight_bit,
            quality=close,
            verified=False,
            vision=True,
        ),
        # Together AI's Tev1 decision models (fine-tuned Qwen3.5) as plain 8-bit
        # `mlx_lm.convert` copies; Together has published no MLX weights.
        ChatModel(
            key="tev1-0.8b",
            label="Tev1-0.8B",
            repo="SirSahOl/Tev1-0.8B-experimental-chat-mlx-8bit",
            revision="93f8a6f58c82fc7ee044ce8207f23adb6ff83c89",
            size=820_036_687,
            license=lambda: t(
                "실험판 (바탕 Qwen3.5: Apache-2.0)", "Experimental (based on Qwen3.5: Apache-2.0)"
            ),
            note=lambda: t(
                "요청을 어느 모델에 보낼지 빠르게 고르는 라우터 (추천)",
                "A router that quickly picks which model gets a request (recommended)",
            ),
            role="router",
        ),
        ChatModel(
            key="tev1-4b",
            label="Tev1-4B",
            repo="SirSahOl/Tev1-4B-experimental-chat-mlx-8bit",
            revision="79ff1476394114d756ad5aaa61cfe2de7c371525",
            size=4_489_716_896,
            license=lambda: t(
                "실험판 (바탕 Qwen3.5: Apache-2.0)", "Experimental (based on Qwen3.5: Apache-2.0)"
            ),
            note=lambda: t(
                "더 정확한 라우터, 메모리를 더 써요", "A more accurate router. Uses more memory"
            ),
            role="router",
        ),
    )
}


Fit = Literal["ok", "tight", "too_big"]


def ram_bytes() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def with_settings(model: ChatModel, chosen: MlxChatConfig) -> ChatModel:
    """`memory` of a model on the SSD, as it is set."""
    if not model.memory:
        return model
    memory = peak_memory(chosen.qwen4_pool, chosen.qwen4_context, chosen.answer_tokens)
    return replace(model, memory=memory)


def fit(model: ChatModel, ram: int) -> Fit:
    """Whether a model sits well in `ram` of unified memory. The GPU may hold about 3/4 of
    it, and the K/V cache and macOS need room too."""
    size = model.memory or model.size
    if size > ram * 0.7:
        return "too_big"
    return "tight" if size > ram * 0.45 else "ok"


def recommended(catalog: dict[str, ChatModel], ram: int) -> set[str]:
    """Per family, the highest-quality variant that fits comfortably (the smallest one
    when none does)."""
    families: dict[str, list[ChatModel]] = {}
    for model in catalog.values():
        families.setdefault(model.family or model.label, []).append(model)
    picks: set[str] = set()
    for variants in families.values():
        roomy = [m for m in variants if fit(m, ram) == "ok"]
        picks.add((roomy[-1] if roomy else min(variants, key=lambda m: m.size)).key)
    return picks


def unavailable(module: str) -> Unavailable | None:
    """Why MLX models using `module` cannot run here, or None."""
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return "mlx_platform"
    try:
        if importlib.util.find_spec(module) is None:
            return "mlx_missing"
    except (ImportError, ValueError):
        return "mlx_missing"
    return None


def chat_unavailable() -> Unavailable | None:
    return unavailable("mlx_lm")


def is_complete(folder: Path, model: Entry) -> bool:
    """A complete, verified download of the pinned revision: its manifest lists config
    and checksummed weights, and every file it lists is there at its verified size. Only
    a folder Argos owns (`owned_files`: nothing reached through a link) counts."""
    if not owned_files(folder):
        return False
    try:
        manifest: dict[str, Any] = json.loads((folder / MANIFEST).read_text())
        files: list[dict[str, Any]] = manifest["files"]
        if manifest.get("revision") != model.revision:
            return False
        names = {str(f["name"]) for f in files}
        weights = [f for f in files if str(f["name"]).endswith(WEIGHTS)]
        if "config.json" not in names or not weights or not all(f.get("sha256") for f in weights):
            return False
        return all((folder / str(f["name"])).stat().st_size == int(f["size"]) for f in files)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def wanted(name: str) -> bool:
    parts = Path(name).parts
    return (
        name.endswith(WANTED_SUFFIXES)
        and name != MANIFEST
        and not Path(name).is_absolute()
        and ".." not in parts
        and not any(p.startswith(".") for p in parts)
    )


# Ownership: Argos removes only what it can prove it made. A model folder's own files are
# the ones its manifest lists; a working folder is Argos's when it carries SCRATCH_MARK.
# Inside a models folder nothing is judged, read as Argos's, removed or moved through a
# symbolic link: a link (a catalog folder, a model or working folder, a manifest, a
# listed file or a folder on its way) makes the place the user's, left as it is.


def linked(*paths: Path) -> bool:
    return any(p.is_symlink() for p in paths)


def _plain(folder: Path, name: str) -> bool:
    """No part of `name` below `folder` is a link."""
    path = folder
    for part in Path(name).parts:
        path = path / part
        if path.is_symlink():
            return False
    return True


def owned_files(folder: Path, repo: str | None = None) -> list[str]:
    """The files of `folder` its Argos manifest lists (for `repo`, when given), then the
    manifest itself; empty when there is no readable manifest, or the folder, its catalog
    folder, the manifest or any listed file is reached through a link."""
    if linked(folder.parent, folder, folder / MANIFEST):
        return []
    try:
        manifest: dict[str, Any] = json.loads((folder / MANIFEST).read_text())
        names = [str(f["name"]) for f in manifest["files"]]
        if repo is not None and manifest.get("repo") != repo:
            return []
    except (OSError, ValueError, KeyError, TypeError):
        return []
    if not all(wanted(n) and _plain(folder, n) for n in names):
        return []
    return [*names, MANIFEST]


APPLE_DOUBLE = b"\x00\x05\x16\x07"  # the magic number every AppleDouble file starts with


def os_metadata(path: Path) -> bool:
    """A file macOS leaves behind on its own (Finder's .DS_Store by its exact name, an
    AppleDouble `._*` on drives without extended attributes by its header): never the
    user's data that blocks anything, never proof that Argos owns a folder, removed along
    with a folder Argos removes. When unsure (a plain `._notes.txt`), it is the user's."""
    if path.name != ".DS_Store" and not path.name.startswith("._"):
        return False
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:  # a link, gone, unreadable
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        return path.name == ".DS_Store" or os.read(fd, len(APPLE_DOUBLE)) == APPLE_DOUBLE
    finally:
        os.close(fd)


def extra_files(folder: Path, names: list[str]) -> list[Path]:
    """What `folder` holds besides `names`, the folders they are in and OS metadata."""
    keep = {Path(n) for n in names} | {p for n in names for p in Path(n).parents}
    return [
        p
        for p in folder.rglob("*")  # links are listed, never followed
        if p.relative_to(folder) not in keep and not (os_metadata(p) and p.is_file())
    ]


def only_owned(folder: Path, repo: str | None = None) -> bool:
    """`folder` is an Argos model folder (for `repo`, when given) holding nothing of the
    user's: only its manifest's files (and OS metadata)."""
    names = owned_files(folder, repo)
    return bool(names) and not extra_files(folder, names)


def _remove_if_empty(folder: Path) -> None:
    """Removes `folder` when nothing but OS metadata is left in it."""
    with contextlib.suppress(OSError):
        left = list(folder.iterdir())
        if all(os_metadata(p) and p.is_file() for p in left):
            for p in left:
                p.unlink()
            folder.rmdir()


def remove_owned(folder: Path, repo: str | None = None) -> None:
    """A model folder's own files (`owned_files`), the manifest last, then the folders
    they were in when only OS metadata is left in them; a folder Argos cannot prove is a
    model folder is not touched, nor any other file or folder in it."""
    names = owned_files(folder, repo)
    for name in names[::-1]:  # the manifest last: it marks the folder complete
        (folder / name).unlink(missing_ok=True)
    held = {p for n in names for p in (folder / n).parents if folder in p.parents}
    if names:
        held.add(folder)
    for path in sorted(held, key=lambda p: len(p.parts), reverse=True):  # deepest first
        _remove_if_empty(path)


def remove_scratch(path: Path) -> None:
    """Removes a working folder of a download or move, only when it is marked as Argos's.
    A folder of that name the user made stays, and stops the download or move."""
    mark = path / SCRATCH_MARK
    if linked(path.parent):
        raise LLMError(f"{path.parent} is a link: left as it is")
    if not path.exists() and not path.is_symlink():
        return
    if linked(path, mark) or not mark.is_file():
        raise LLMError(f"{path} was not made by Argos: left as it is")
    shutil.rmtree(path)  # its own links are removed, never followed


def make_scratch(path: Path) -> None:
    remove_scratch(path)  # a quit download's or move's leftovers
    path.mkdir(parents=True)
    write_new(path / SCRATCH_MARK, b"")


def free_for(folder: Path, model: Entry) -> bool:
    """Nothing of the user's is in the way of installing `model` at `folder`: it is
    absent, or an Argos copy of the same model holding nothing else (an older revision is
    replaced)."""
    if linked(folder.parent):
        return False
    if not folder.exists() and not folder.is_symlink():
        return True
    return only_owned(folder, model.repo)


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


async def _pieces(http: httpx2.AsyncClient, url: str, name: str) -> AsyncGenerator[bytes]:
    """A file's bytes, taken up where they stopped when the connection breaks: one file of a
    model can be 18 GB."""
    size, waits = 0, iter(RETRY_WAITS)
    while True:
        try:
            rest = {"Range": f"bytes={size}-"} if size else {}
            async with http.stream("GET", url, headers=rest) as response:
                if response.status_code >= 400 or (size and response.status_code != 206):
                    raise LLMError(f"{name}: HTTP {response.status_code}")
                async for piece in response.aiter_bytes(1 << 20):
                    size, waits = size + len(piece), iter(RETRY_WAITS)
                    yield piece
                return
        except httpx2.TransportError as exc:
            if (wait := next(waits, None)) is None:
                raise
            log.info("%s broke off after %d bytes (%r): again in %d s", name, size, exc, wait)
            await asyncio.sleep(wait)


def _install(partial: Path, target: Path, model: Entry, files: list[RemoteFile]) -> None:
    """Writes the manifest (what was verified) last, then renames the folder into place."""
    entries = [
        {"name": f.name, "size": (partial / f.name).stat().st_size, "sha256": f.sha256}
        for f in files
    ]
    manifest = {"repo": model.repo, "revision": model.revision, "files": entries}
    if not free_for(target, model):  # checked before anything is removed
        raise LLMError(f"{target} holds files Argos did not put there: left as it is")
    write_new(partial / MANIFEST, json.dumps(manifest, indent=1).encode())
    (partial / SCRATCH_MARK).unlink()
    old = target.with_name(f".replaced-{target.name}-{uuid.uuid4().hex[:8]}")
    if target.exists():
        target.rename(old)  # the older copy stays whole until the new one is in place
    try:
        partial.rename(target)
    except OSError:
        if old.exists():
            old.rename(target)
        raise
    if old.exists():
        remove_owned(old, model.repo)


def _add(partial: Path, target: Path, model: Entry, file: RemoteFile) -> None:
    """One more verified file for the download in `target`: into place, then on its
    manifest, so that it is moved and deleted with the others."""
    if not is_complete(target, model):
        raise LLMError(f"{target} is not a complete download any more")
    (partial / file.name).replace(target / file.name)
    manifest: dict[str, Any] = json.loads((target / MANIFEST).read_text())
    entry = {"name": file.name, "size": file.size, "sha256": file.sha256}
    manifest["files"] = [f for f in manifest["files"] if f["name"] != file.name] + [entry]
    replace_with(target / MANIFEST, json.dumps(manifest, indent=1).encode())


class ModelsLocation:
    """Where the in-app models live: `data_dir/models`, or the folder picked in Settings.
    The pick is a small file in data_dir, not an app_setting: no row to undo or to bring
    back with a database backup, and only the settings API writes it (agents and MCP have
    no tool for it). A picked folder that is gone (a drive unplugged) is `missing`: it is
    never re-created or swapped for the default behind the user's back."""

    def __init__(self, data_dir: Path) -> None:
        self.default = data_dir / "models"
        self.file = data_dir / LOCATION_FILE
        self.custom = self._read()
        self.moving: Job | None = None  # the "모델 옮기기" job (model_move.py)

    def _read(self) -> Path | None:
        try:
            path = Path(str(json.loads(self.file.read_text())["path"]))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("unreadable %s: models stay in %s", self.file, self.default)
            return None
        return path if path.is_absolute() else None

    @property
    def path(self) -> Path:
        return self.custom or self.default

    def missing(self) -> bool:
        return self.custom is not None and not self.custom.is_dir()

    def busy(self) -> bool:
        return self.moving is not None and not self.moving.task.done()

    def set(self, path: Path) -> None:
        """Switches to `path` (the default clears the pick), written atomically."""
        if path == self.default:
            self.file.unlink(missing_ok=True)
            self.custom = None
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        replace_with(self.file, json.dumps({"path": str(path)}).encode())
        self.custom = path


def adopt_v03(models: Path) -> list[str]:
    """v0.3 kept chat and router models in `data_dir/models/<key>`, now they are in
    `data_dir/models/mlx/<key>`. A complete download of a current catalog entry (same
    revision) moves into place with one rename when that folder is free; anything else
    (a model no longer in the catalog, a partial folder) is left alone."""
    moved: list[str] = []
    for model in CHAT_CATALOG.values():
        old, new = models / model.key, models / "mlx" / model.key
        if linked(new.parent, new) or new.exists() or not is_complete(old, model):
            continue
        if not only_owned(old):  # files of the user's in it: the folder stays
            continue
        try:
            new.parent.mkdir(parents=True, exist_ok=True)
            old.rename(new)
        except OSError as exc:
            log.warning("could not move the v0.3 model %s into place: %s", model.key, exc)
            continue
        moved.append(model.key)
    return moved


class MlxDownloads[E: Entry]:
    """A catalog's state on this Mac and its downloads (one job per model). Tests swap
    `check` (MLX availability) and give `transport`."""

    def __init__(
        self,
        settings: Settings,
        supervisor: JobSupervisor,
        runtime: MlxLocalRuntime,
        catalog: dict[str, E],
        folder: str,
        check: Callable[[], Unavailable | None],
        transport: httpx2.AsyncBaseTransport | None = None,
        location: ModelsLocation | None = None,
    ) -> None:
        self.settings = settings
        self.location = location or ModelsLocation(settings.data_dir)
        self.supervisor = supervisor
        self.runtime = runtime
        self.catalog = catalog
        self.folder = folder
        self.check = check
        self.transport = transport
        self.jobs: dict[str, Job] = {}
        self.adding: set[str] = set()  # whose job gets only the extra file of a ready model
        # Held while a model is put to use, its download starts or it is deleted: the
        # three never interleave (a model in use is never removed underneath).
        self.lock = asyncio.Lock()

    def entry(self, key: str) -> E:
        model = self.catalog.get(key)
        if model is None:
            raise services.NotFoundError(f"no MLX model {key}", "mlx_model")
        return model

    def root(self) -> Path:
        return self.location.path / self.folder

    def model_dir(self, key: str) -> Path:
        return self.root() / self.entry(key).key

    def downloaded(self, key: str) -> bool:
        model = self.catalog.get(key)
        return model is not None and is_complete(self.root() / model.key, model)

    def sees(self, model: ChatModel) -> bool:
        """Whether it can be shown pictures: what the files hold, once they are here."""
        if self.downloaded(model.key):
            return takes_images(str(self.model_dir(model.key)))
        return model.vision

    def runtime_id(self, path: Path) -> str:
        """The id the runtime holds this model under once loaded."""
        return str(path)

    def job(self, key: str) -> Job | None:
        job = self.jobs.get(key)
        return job if job is not None and not job.task.done() else None

    def state(self, key: str) -> State:
        if self.job(key) is not None and key not in self.adding:
            return "downloading"
        return "ready" if self.downloaded(key) else "absent"

    def lacks(self, key: str) -> Extra | None:
        """The file a downloaded model could still get."""
        extra = self.entry(key).extra
        if extra is None or not self.downloaded(key):
            return None
        return None if extra.file.name in owned_files(self.model_dir(key)) else extra

    def download(self, key: str, only_extra: bool = False) -> Job | None:
        """Starts the download job (or returns the running one); None when downloaded.
        `only_extra`: for a downloaded model, the file it `lacks`."""
        model = self.entry(key)
        if (running := self.job(key)) is not None:
            return running
        extra = self.lacks(key) if only_extra else None
        if only_extra and extra is None and not self.downloaded(key):
            raise services.ConflictError("download the model first", "mlx_not_downloaded")
        if extra is None and self.downloaded(key):
            return None
        if (why := self.check()) is not None:
            raise services.ConflictError("MLX cannot run on this computer", why)
        self.refuse_while_moving()
        if not free_for(self.model_dir(key), model):
            raise services.ConflictError(
                f"{self.model_dir(key)} already exists and is not an Argos download",
                "models_folder_taken",
            )
        root = self.root()
        root.mkdir(parents=True, exist_ok=True)
        size = extra.file.size if extra else model.size
        if shutil.disk_usage(root).free < size * 1.1:
            raise services.ConflictError("not enough disk space", "disk_full")
        holder: list[Job] = []
        job = self.supervisor.start(
            t(f"모델 받기: {model.label}", f"Model download: {model.label}"),
            self._download(
                model,
                extra,
                lambda line: self.supervisor.note(holder[0], line),
                lambda done, total: self.supervisor.progress(holder[0], done, total),
            ),
            kind="download",
            ref=key,
        )
        holder.append(job)
        self.jobs[key] = job
        self.adding.add(key) if extra else self.adding.discard(key)
        return job

    async def delete(self, key: str) -> None:
        model = self.entry(key)
        if self.job(key) is not None:
            raise services.ConflictError("the model is still downloading", "mlx_downloading")
        self.refuse_while_moving()
        target = self.model_dir(model.key)
        async with self.runtime.lock:  # never removed under a running call
            self._forget(target)
            await _in_thread(remove_owned, target, model.repo)

    def refuse_while_moving(self) -> None:
        if self.location.busy():
            raise services.ConflictError("the models are being moved", "models_moving")
        if self.location.missing():
            raise services.ConflictError(
                f"the models folder {self.location.path} is not there", "models_location_missing"
            )

    def _forget(self, target: Path) -> None:
        """Drops the loaded weights and kept prompt cache of the model in `target`, whose
        files are about to go or be replaced (the runtime lock is held)."""
        held = self.runtime.model_id or ""
        if held.removesuffix(VISION) == self.runtime_id(target):  # also with its vision part
            self.runtime.unload()
        if self.runtime.memo.model_id == self.runtime_id(target):
            self.runtime.memo.clear()

    async def _download(
        self,
        model: E,
        only: Extra | None,
        note: Callable[[str], None],
        progress: Callable[[int, int], None],
    ) -> None:
        partial = self.root() / f".partial-{model.key}"
        endpoint = self.settings.hf_endpoint.rstrip("/")
        try:
            await _in_thread(make_scratch, partial)
            async with httpx2.AsyncClient(
                follow_redirects=True,  # files are served from Hugging Face's CDN
                timeout=httpx2.Timeout(30, read=120),
                transport=self.transport,
                # Files as they are: a compressed one could not go on where it broke.
                headers={"User-Agent": "Argos", "Accept-Encoding": "identity"},
            ) as http:
                files = [] if only else await self._list(http, endpoint, model)
                if extra := model.extra:  # pinned here, not in the list
                    files = [*(f for f in files if f.name != extra.file.name), extra.file]
                total = sum(f.size for f in files) or model.size
                n, mb = len(files), f"{total / 1e6:.0f} MB"
                note(t(f"파일 {n}개 · {mb}", f"{n} {'file' if n == 1 else 'files'} · {mb}"))
                limit = int(model.size * 1.25)
                done = 0
                progress(0, total)
                for file in files:
                    where = extra if extra and file is extra.file else model
                    url = f"{endpoint}/{where.repo}/resolve/{where.revision}/{file.name}"
                    path = partial / file.name
                    await _in_thread(_make_parent, path)
                    digest = hashlib.sha256()
                    size = 0
                    # Never through a file or link that appeared meanwhile.
                    handle = await _in_thread(path.open, "xb")
                    try:
                        async with contextlib.aclosing(_pieces(http, url, file.name)) as pieces:
                            async for piece in pieces:
                                await _in_thread(handle.write, piece)
                                digest.update(piece)
                                size += len(piece)
                                if size > file.size > 0:
                                    raise LLMError(f"{file.name} is larger than listed")
                                if done + size > limit:
                                    raise LLMError("the download is larger than the model")
                                progress(min(done + size, total - 1), total)
                    finally:
                        await _in_thread(handle.close)
                    if file.size and size != file.size:
                        raise LLMError(f"{file.name} was cut short")
                    if file.sha256 is not None and digest.hexdigest() != file.sha256:
                        raise LLMError(f"{file.name} does not match its published checksum")
                    done += size
                progress(total, total)
            target = self.model_dir(model.key)
            async with self.runtime.lock:  # new weights at the same path: old K/V is stale
                self._forget(target)
                if only:
                    await _in_thread(_add, partial, target, model, only.file)
                else:
                    await _in_thread(_install, partial, target, model, files)
            if not await _in_thread(self.downloaded, model.key):
                raise LLMError("the downloaded files did not check out")
            note(t("완료: 검증한 파일만 설치", "Done: only verified files installed"))
        finally:
            # A failed or cancelled download leaves nothing (a folder not its own stays).
            with contextlib.suppress(OSError, LLMError):
                await _in_thread(remove_scratch, partial)

    async def _list(self, http: httpx2.AsyncClient, endpoint: str, model: E) -> list[RemoteFile]:
        url = f"{endpoint}/api/models/{model.repo}/revision/{model.revision}"
        response = await http.get(url, params={"blobs": "true"})
        if response.status_code >= 400:
            raise LLMError(f"the file list was refused: HTTP {response.status_code}")
        siblings: list[dict[str, Any]] = response.json().get("siblings", [])
        files: list[RemoteFile] = []
        for sibling in siblings:
            name = str(sibling.get("rfilename", ""))
            if not wanted(name):
                continue
            lfs: dict[str, Any] = sibling.get("lfs") or {}
            sha = lfs.get("sha256")
            files.append(RemoteFile(name, int(sibling.get("size") or 0), str(sha) if sha else None))
        weights = [f for f in files if f.name.endswith(WEIGHTS)]
        if not any(f.name == "config.json" for f in files) or not weights:
            raise LLMError("the model has no config or weights")
        if any(f.sha256 is None for f in weights):  # nothing to check them against
            raise LLMError("the weights have no published checksum")
        if sum(f.size for f in files) > model.size * 1.25:
            raise LLMError("the model is far larger than listed")
        return files


class MlxChatModels(MlxDownloads[ChatModel]):
    """The chat and router catalog (`<models>/mlx`)."""

    def __init__(
        self,
        settings: Settings,
        supervisor: JobSupervisor,
        runtime: MlxLocalRuntime,
        transport: httpx2.AsyncBaseTransport | None = None,
        location: ModelsLocation | None = None,
    ) -> None:
        super().__init__(
            settings,
            supervisor,
            runtime,
            CHAT_CATALOG,
            "mlx",
            chat_unavailable,
            transport,
            location,
        )

    def resolve(self, model_id: str) -> str:
        """A catalog repo always names its folder in the models folder: it runs from the
        verified download there, and when there is none (not downloaded, or the folder's
        drive is gone) it fails to load with a clear error instead of mlx-lm fetching the
        model from the Hub behind the user's back. Anything else (another repo, a path)
        goes to mlx-lm unchanged."""
        for model in self.catalog.values():
            if model.repo == model_id:
                return str(self.root() / model.key)
        return model_id

    def sampling_for(self, model_id: str, thinking: bool, pictures: bool) -> Sampling:
        """The maker's values for what `resolve` gave (a folder, or a Hub repo that mlx-lm
        has fetched by now)."""
        if self.settings.mlx_greedy:
            return GREEDY
        for model in self.catalog.values():
            if model_id in (model.repo, str(self.root() / model.key)):
                advice = ADVICE.get(model.family or model.label)
                return advice.pick(thinking, pictures) if advice else GREEDY
        name = "generation_config.json"
        if Path(model_id).is_absolute():
            return advised(Path(model_id) / name)
        hub: Any = importlib.import_module("huggingface_hub")
        found = hub.try_to_load_from_cache(model_id, name)
        return advised(Path(found) if isinstance(found, str) else None)

    def thinks(self, model_id: str) -> bool:
        """Whether a chat turn thinks when the composer says nothing, for what `resolve` gave."""
        return any(
            m.thinks and model_id in (m.repo, str(self.root() / m.key))
            for m in self.catalog.values()
        )

    def is_router(self, model_id: str) -> bool:
        """A decision model: it picks a letter and cannot chat."""
        return any(m.repo == model_id and m.role == "router" for m in self.catalog.values())
