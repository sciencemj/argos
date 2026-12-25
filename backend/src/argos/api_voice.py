"""Voice API: the in-app speech catalog (download, select, delete), push-to-talk
transcription and dictation cleanup. Audio is decoded in memory and never stored."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from argos import mlx_voice, services, voice_polish
from argos.api import USER, HubDep, Session
from argos.mlx_voice import MlxVoiceModels
from argos.runtime import LLMError
from argos.schemas import (
    VoiceConfig,
    VoiceModelOut,
    VoicePolishIn,
    VoiceSettingsOut,
    VoiceTextOut,
)

router = APIRouter(prefix="/api/v1")

_WAV_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}},
    }
}


def _store(request: Request) -> MlxVoiceModels:
    return request.app.state.mlx_voice


StoreDep = Annotated[MlxVoiceModels, Depends(_store)]


async def _config(session: AsyncSession) -> VoiceConfig:
    return VoiceConfig.model_validate(await services.get_setting(session, mlx_voice.SETTING) or {})


async def _out(session: AsyncSession, store: MlxVoiceModels) -> VoiceSettingsOut:
    config = await _config(session)
    models: list[VoiceModelOut] = []
    for m in store.catalog.values():
        job = store.job(m.key)
        state = store.state(m.key)
        models.append(
            VoiceModelOut(
                key=m.key,
                label=m.label,
                repo=m.repo,
                size=m.size,
                license=m.license,
                note=m.note,
                state="in_use" if state == "ready" and m.key == config.model else state,
                job_id=job.id if job else None,
            )
        )
    return VoiceSettingsOut(
        model=config.model,
        polish_enabled=config.polish_enabled,
        unavailable=store.check(),
        models=models,
    )


@router.get("/voice/settings")
async def get_voice_settings(session: Session, store: StoreDep) -> VoiceSettingsOut:
    return await _out(session, store)


@router.put("/voice/settings")
async def put_voice_settings(
    body: VoiceConfig, session: Session, hub: HubDep, store: StoreDep
) -> VoiceSettingsOut:
    """A downloaded catalog model, or None for the browser's speech recognition."""
    async with store.lock:  # a model being deleted cannot be selected meanwhile
        if body.model is not None:
            store.entry(body.model)
            if (why := store.check()) is not None:
                raise services.ConflictError("MLX cannot run on this computer", why)
            if not store.downloaded(body.model):
                raise services.ConflictError("download the model first", "mlx_not_downloaded")
        await services.set_setting(session, hub, mlx_voice.SETTING, body.model_dump(), USER)
    return await _out(session, store)


@router.post("/voice/models/{key}/download")
async def download_voice_model(key: str, session: Session, store: StoreDep) -> VoiceSettingsOut:
    """Starts the "모델 받기" job (progress in /activity); already downloaded: nothing."""
    async with store.lock:
        store.download(key)
    return await _out(session, store)


@router.delete("/voice/models/{key}")
async def delete_voice_model(key: str, session: Session, store: StoreDep) -> VoiceSettingsOut:
    store.entry(key)
    async with store.lock:  # checked and removed with no selection in between
        if (await _config(session)).model == key:
            raise services.ConflictError("the model is in use: choose another first", "mlx_in_use")
        await store.delete(key)
    return await _out(session, store)


@router.post("/voice/transcribe", openapi_extra=_WAV_BODY)
async def transcribe(request: Request, session: Session, store: StoreDep) -> VoiceTextOut:
    """The body is 16 kHz mono 16-bit WAV (at most 25 MB), held in memory only. Run on
    the selected in-app model, then cleaned by a local model when cleanup is on."""
    body = bytearray()
    async for piece in request.stream():
        body += piece
        if len(body) > mlx_voice.MAX_AUDIO_BYTES:
            raise services.InvalidError("the recording is too long", "voice_too_large")
    samples = mlx_voice.decode_wav(bytes(body))
    del body
    config = await _config(session)
    async with store.lock:  # the model is not deleted underneath
        if config.model is None:
            raise services.ConflictError("no speech model is selected", "voice_off")
        if (why := store.check()) is not None:
            raise services.ConflictError("MLX cannot run on this computer", why)
        if not store.downloaded(config.model):
            raise services.ConflictError("download the model first", "mlx_not_downloaded")
        try:
            raw = await store.transcribe(config.model, samples) if samples else ""
        except LLMError as exc:
            raise services.ConflictError(f"transcription failed: {exc}", "voice_failed") from exc
    if not config.polish_enabled:
        return VoiceTextOut(
            raw_text=raw, text=raw, polished=False, polish_skipped_reason="disabled"
        )
    state = request.app.state
    return await voice_polish.polish(
        session, raw, state.locality, state.llm_factory, state.sessionmaker
    )


@router.post("/voice/polish")
async def polish(body: VoicePolishIn, request: Request, session: Session) -> VoiceTextOut:
    """Cleans a dictation (e.g. the browser's speech recognition) with a local model only."""
    state = request.app.state
    return await voice_polish.polish(
        session, body.text, state.locality, state.llm_factory, state.sessionmaker
    )
