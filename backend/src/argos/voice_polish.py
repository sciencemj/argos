"""Voice-note cleanup in the manner of Typeless: fillers, stutters and self-corrections out,
punctuation and lists in, meaning untouched. Only a model on this Mac or the user's
network (the router's fast local tier) ever reads the dictation; without one the raw
text comes back unchanged."""

import asyncio
import logging
import re

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import outgoing, privacy
from argos.dreaming import pick_local
from argos.i18n import t
from argos.providers import LLMFactory, LocalityProbe
from argos.runtime import MlxChatLLM, Msg, complete
from argos.schemas import VoiceTextOut

log = logging.getLogger(__name__)
TIMEOUT = 60.0


def system_prompt() -> str:
    return t(
        """너는 받아쓰기 정리기야. 사용자가 말로 받아쓴 글을 깔끔한 글로 고쳐.

규칙:
1. 추임새·말더듬·반복을 지워
   ("음", "어", "그니까", "약간", "뭐랄까", 같은 말 되풀이 등).
2. 말하다가 고친 부분은 고친 내용만 남겨.
   ("A로 하자, 아니 B로 하자"라고 했으면 B만 남겨.)
3. 문장부호와 문단을 바로잡고, 말로 나열한 항목·단계는 목록으로 정리해.
4. 뜻, 고유명사, 숫자, 의도는 그대로 둬. 없는 내용을 더하거나 답하지 마.
   질문이어도 답하지 말고 질문을 정리해.
5. 한국어와 영어가 섞여 있으면 섞인 그대로 둬. 영어 단어를 번역하지 말고 말투도 바꾸지 마.

정리한 글만 출력해. 설명, 따옴표, 머리말은 쓰지 마.""",
        """You clean up dictation. Turn what the user dictated into clean written text.

Rules:
1. Remove fillers, stutters and repetitions
   ("um", "uh", "like", "you know", "I mean", the same words said again, and so on).
2. Where the speaker corrected themselves, keep only the correction.
   (For "let's go with A, no, B", keep only B.)
3. Fix the punctuation and paragraphs, and turn items or steps they listed into a list.
4. Keep the meaning, names, numbers and intent as they are. Add nothing and answer nothing.
   Even if it is a question, do not answer it: clean up the question.
5. Keep the language that was spoken. If languages are mixed, leave them mixed. Do not
   translate any words and do not change the tone.

Write only the cleaned-up text. No explanation, quotation marks or heading.""",
    )


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


async def polish(
    session: AsyncSession,
    text: str,
    where: LocalityProbe,
    llm_factory: LLMFactory,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> VoiceTextOut:
    raw = text.strip()
    if not raw:
        return VoiceTextOut(raw_text=raw, text=raw, polished=False, polish_skipped_reason="empty")
    found = await pick_local(session, where)
    if found is None:  # never sent to the cloud
        return VoiceTextOut(
            raw_text=raw, text=raw, polished=False, polish_skipped_reason="no_local_provider"
        )
    provider, model_id = found
    try:
        local = {privacy.LOCAL}
        llm = await outgoing.connect(llm_factory, provider, model_id, where, sessionmaker, local)
        if isinstance(llm.inner, MlxChatLLM):
            llm.inner.thinking = False
            llm.inner.keep_prompt = False
            llm.inner.greedy = True
        messages = [Msg("system", system_prompt(), sources=set()), Msg("user", raw, sources=local)]
        answer = await asyncio.wait_for(complete(llm, messages), TIMEOUT)
    except Exception as exc:  # model down or slow: the dictation is still there
        log.info("voice polish failed: %s", type(exc).__name__)
        return VoiceTextOut(
            raw_text=raw, text=raw, polished=False, polish_skipped_reason="model_error"
        )
    cleaned = _THINK.sub("", answer.text).strip()
    # Cleanup only shortens or reflows: an empty or much longer answer is the model talking.
    if not cleaned or len(cleaned) > len(raw) * 1.5 + 40:
        return VoiceTextOut(
            raw_text=raw, text=raw, polished=False, polish_skipped_reason="model_error"
        )
    return VoiceTextOut(raw_text=raw, text=cleaned, polished=True)
