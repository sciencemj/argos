"""The agent's browser for the app: its state, the download, closing it, and the live
screen with the user's own input over `/ws/browser`."""

import asyncio
import contextlib
import logging
from collections import deque
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect

from argos.agent_browser import AgentBrowser
from argos.schemas import BrowserOut
from argos.ws import origin_allowed

router = APIRouter()
log = logging.getLogger(__name__)


def _browser(request: Request) -> AgentBrowser:
    return request.app.state.browser


BrowserDep = Annotated[AgentBrowser, Depends(_browser)]


@router.get("/api/v1/browser")
async def get_browser(browser: BrowserDep) -> BrowserOut:
    return BrowserOut(**browser.state())


@router.post("/api/v1/browser/install", status_code=202)
async def install_browser(browser: BrowserDep) -> BrowserOut:
    browser.install()
    return BrowserOut(**browser.state())


@router.delete("/api/v1/browser")
async def close_browser(browser: BrowserDep) -> BrowserOut:
    await browser.close()
    return BrowserOut(**browser.state())


@router.websocket("/ws/browser")
async def browser_socket(websocket: WebSocket) -> None:
    """Out: {type: state|frame|pointer}. In: look (whether this screen shows the `picture`
    and has the `panel` open), control, size (the panel's), and while the user has the
    browser, click, key, text, compose (text not finished yet), scroll, goto, back, forward
    and reload. A frame has the number of its page's size (`size`), a click and a scroll the
    number of the frame they were made on. What comes in while the browser is busy waits in
    order: scrolls one behind the other become one, and of `compose` the last counts."""
    extra: list[str] = websocket.app.state.settings.ws_allowed_origins
    if not origin_allowed(websocket.headers.get("origin"), extra):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    browser: AgentBrowser = websocket.app.state.browser
    queue = browser.watch()

    async def send() -> None:
        while True:
            await websocket.send_json(await queue.get())

    waiting: deque[tuple[int, dict[str, Any]]] = deque()  # with the turn it was sent in
    more = asyncio.Event()
    took = gone = False
    gave = 0  # hand-backs by this very screen: what it sent after one still counts

    def take(message: dict[str, Any]) -> None:
        turn, kind = browser.turn - gave, message.get("type")
        sent, last = waiting[-1] if waiting else (turn, {})
        if sent == turn and last.get("type") == kind == "compose":
            waiting.pop()
        elif sent == turn and last.get("type") == kind == "scroll":
            # Not one up and one down: at the end of a page they do not add up.
            if last.get("size") == message.get("size") and (last["dy"] < 0) == (message["dy"] < 0):
                last["dy"] += message["dy"]
                return
        waiting.append((turn, message))
        more.set()

    async def act(message: dict[str, Any]) -> None:
        nonlocal took, gave
        if message.get("type") == "control":
            took = bool(message.get("on"))
            before = browser.turn
            browser.control(took)
            gave += browser.turn - before
        elif message.get("type") == "size":
            browser.resize(float(message["height"]))
        else:
            await browser.input(message)

    async def work() -> None:
        while waiting or not gone:
            if not waiting:
                more.clear()
                await more.wait()
                continue
            turn, message = waiting.popleft()
            # Someone else handed the browser back since.
            if turn != browser.turn - gave and message.get("type") != "size":
                continue
            try:
                await act(message)
            except Exception:  # a page that moved on, a bad address: keep the screen up
                log.info("browser input failed", exc_info=True)

    sender, worker = asyncio.create_task(send()), asyncio.create_task(work())
    try:
        while True:
            received: Any = await websocket.receive_json()
            if not isinstance(received, dict):
                continue
            message = cast(dict[str, Any], received)
            if message.get("type") == "look":  # waits for nothing: they look now
                browser.look(queue, bool(message.get("picture")), bool(message.get("panel")))
                continue
            if message.get("type") == "scroll":
                try:
                    message["dy"] = float(message["dy"])
                except (KeyError, TypeError, ValueError):
                    continue
            take(message)
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        gone = True
        more.set()
        try:
            await worker  # what was pressed before the panel closed still counts, then:
        finally:
            if took:  # a closed panel hands the browser back
                browser.control(False)
            browser.unwatch(queue)
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await sender
