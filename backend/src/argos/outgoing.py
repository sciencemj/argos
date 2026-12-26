"""The one way to a model, and the one gate before every request that leaves this Mac.

`connect` is the only caller of the LLM factory: what it returns looks at the finished
request, right before it is sent, and refuses it when any part came from something that is
not public now (`privacy.OPEN`, one read together with the current space). A message that
does not say where it came from counts as unknown, never as public.
`tests/test_sources.py` fails when a model is reached in another way."""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import replace

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import privacy, services
from argos.models import UNKNOWN, ModelProvider
from argos.providers import LLMFactory, LocalityProbe
from argos.runtime import LLM, Event, Msg, ToolSpec


async def allow(sessionmaker: async_sessionmaker[AsyncSession], sources: Iterable[str]) -> None:
    """Raises unless all of `sources` is public now. Nothing may be added to what is sent
    after this. Also what an answer to an outside agent (MCP) passes."""
    async with sessionmaker() as session:
        if await privacy.hidden(session, sources):
            raise services.ForbiddenError(
                "became_private: something in this conversation is private, so it is not sent "
                "to a cloud model",
                "private_cloud_blocked",
            )


class Outgoing:
    """An LLM behind the gate. `inner` is for its settings; only `stream` reaches it."""

    def __init__(
        self,
        inner: LLM,
        cloud: Callable[[], bool],
        sessionmaker: async_sessionmaker[AsyncSession],
        sources: Iterable[str],
        told: Callable[[set[str]], Awaitable[None]] | None,
    ) -> None:
        self.inner = inner
        self.cloud = cloud
        self.sessionmaker = sessionmaker
        self.sources = frozenset(sources)
        self.told = told
        self.vision = bool(getattr(inner, "vision", True))
        self.looks_once = bool(getattr(inner, "looks_once", False))

    async def stream(self, messages: list[Msg], tools: list[ToolSpec]) -> AsyncIterator[Event]:
        sources = set(self.sources)
        for message in messages:
            sources |= {UNKNOWN} if message.sources is None else message.sources
        if self.told is not None:
            await self.told(sources)
        if self.cloud():  # asked now: a model name may have come to mean a cloud one
            await allow(self.sessionmaker, sources)
            messages = [replace(m, thoughts="") for m in messages]  # whatever they are about
        async for event in self.inner.stream(messages, tools):
            yield event


async def connect(
    factory: LLMFactory,
    provider: ModelProvider,
    model_id: str,
    where: LocalityProbe,
    sessionmaker: async_sessionmaker[AsyncSession],
    sources: Iterable[str] = (),
    told: Callable[[set[str]], Awaitable[None]] | None = None,
) -> Outgoing:
    """`sources`: what holds for every request besides its messages ({LOCAL}: this never
    goes to the cloud). `told` hears what each request is made from, before it is sent."""
    inner = await factory(provider, model_id)
    return Outgoing(
        inner, lambda: where(provider, model_id) == "cloud", sessionmaker, sources, told
    )
