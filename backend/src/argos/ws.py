import asyncio
import contextlib
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

# A client this far behind is dropped; it reconnects and refetches everything.
QUEUE_SIZE = 1000


class Hub:
    """Fans kernel events out to every connected /ws client. Messages are delivered after
    the write commits, so a client that refetches on an event always sees the change."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue[dict[str, Any] | None]] = set()

    @property
    def clients(self) -> int:
        return len(self._queues)

    def subscribe(self) -> asyncio.Queue[dict[str, Any] | None]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(QUEUE_SIZE)
        self._queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any] | None]) -> None:
        self._queues.discard(queue)

    def publish(self, message: dict[str, Any]) -> None:
        for queue in list(self._queues):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                self._end(queue)

    def close(self) -> None:
        """Ends every connection (server shutdown)."""
        for queue in list(self._queues):
            self._end(queue)

    def _end(self, queue: asyncio.Queue[dict[str, Any] | None]) -> None:
        self._queues.discard(queue)
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)  # sentinel: the endpoint closes the socket


router = APIRouter()


LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def origin_allowed(origin: str | None, allowed: list[str]) -> bool:
    """/ws has no login (loopback + tailnet only), so a page on another site must not open
    it from the user's browser. Allowed: no Origin (not a browser: CLI, tests), a loopback
    page, or an origin in ARGOS_WS_ALLOWED_ORIGINS (e.g. the tailscale serve address).
    Host is never trusted: a DNS-rebinding page sends a matching Host and Origin."""
    if origin is None or origin in allowed:
        return True
    parsed = urlsplit(origin)
    return parsed.scheme in ("http", "https") and parsed.hostname in LOOPBACK


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    hub: Hub = websocket.app.state.hub
    extra: list[str] = websocket.app.state.settings.ws_allowed_origins
    if not origin_allowed(websocket.headers.get("origin"), extra):
        await websocket.close(code=1008)  # before accept: the handshake is refused (403)
        return
    await websocket.accept()
    queue = hub.subscribe()
    # Clients send nothing; receiving only notices the disconnect.
    receiver = asyncio.create_task(_until_disconnect(websocket))
    try:
        while True:
            getter = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait({getter, receiver}, return_when=asyncio.FIRST_COMPLETED)
            if getter not in done:
                getter.cancel()
                return
            message = getter.result()
            if message is None:
                await websocket.close()
                return
            await websocket.send_json(message)
    except WebSocketDisconnect:
        pass
    finally:
        hub.unsubscribe(queue)
        receiver.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await receiver


async def _until_disconnect(websocket: WebSocket) -> None:
    with contextlib.suppress(WebSocketDisconnect):
        while True:
            await websocket.receive_text()
