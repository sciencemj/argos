"""The agent's browser: what may be reached, what is asked first, and the hand-over."""

import asyncio
import io
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx2
import openai
import pytest
import uvloop
from fastapi.testclient import TestClient
from PIL import Image

from argos import browser_proxy
from argos.agent_browser import (
    _DESCRIBE,  # pyright: ignore[reportPrivateUsage]
    HEIGHT,
    RISKY,
    WIDTH,
    AgentBrowser,
    BrowserError,
    Element,
    PlaywrightDriver,
    explain,
    shrink,
)
from argos.browser_proxy import PublicProxy, public
from argos.config import Settings
from argos.context_window import PICTURE
from argos.harness import MAX_RESULT_CHARS, run_loop
from argos.main import create_app
from argos.runtime import (
    Completion,
    Msg,
    OpenAIChatLLM,
    ToolCall,
    anthropic_messages,
    complete,
    openai_messages,
)
from argos.supervisor import JobSupervisor
from argos.tools import ToolContext, ToolDef, _asked_for, core_tools  # pyright: ignore[reportPrivateUsage]


class FakeDriver:
    def __init__(self) -> None:
        self.elements = {
            "e1": Element("자세히 보기"),
            "e2": Element("과제 제출", submits=True),
            "e3": Element("암호", password=True),
        }
        self.done: list[tuple[str, Any]] = []
        self.sizes: list[int] = []  # opened with, then resized to
        self.url = "about:blank"
        self.page = "- button [ref=e1]"
        self.shown: list[bool] = []  # asked for pictures, or for none
        self.shows = 0  # pictures in view
        self.gone: set[str] = set()  # addresses that answer with 404
        self.loads = 0

    async def start(
        self, on_frame: Callable[[str, int], None], height: int, on_load: Callable[[bool], None]
    ) -> None:
        self.sizes.append(height)
        self.on_frame = on_frame

    async def show(self, on: bool) -> None:
        self.shown.append(on)
        if on:
            self.on_frame("Zm9v", self.sizes[-1])

    async def resize(self, height: int) -> str | None:
        self.sizes.append(height)
        return "bmV3"

    async def goto(self, url: str) -> int | None:
        self.url = url
        self.loads += 1
        return 404 if url in self.gone else 200

    async def back(self) -> None:
        self.done.append(("back", None))

    async def forward(self) -> None:
        self.done.append(("forward", None))

    async def reload(self) -> None:
        self.done.append(("reload", None))

    async def ways(self) -> tuple[bool, bool]:
        return True, False

    async def snapshot(self) -> str:
        return self.page

    async def pictures(self) -> int:
        return self.shows

    async def screenshot(self) -> str:
        return "anBn"

    async def describe(self, ref: str) -> Element:
        return replace(self.elements[ref], url=self.url, node=(self.loads, ref))

    async def same(self, ref: str, asked: Element) -> bool:
        return asked.node == (self.loads, ref)

    async def click(self, ref: str) -> tuple[float, float] | None:
        self.done.append(("click", ref))
        return (1, 2)

    async def fill(self, ref: str, text: str) -> None:
        self.done.append(("fill", text))

    async def enter(self, ref: str) -> None:
        self.done.append(("enter", ref))

    async def mouse(self, x: float, y: float) -> None:
        self.done.append(("mouse", (x, y)))

    async def key(self, key: str) -> None:
        self.done.append(("key", key))

    async def insert(self, text: str) -> None:
        self.done.append(("text", text))

    async def compose(self, text: str) -> None:
        self.done.append(("compose", text))

    async def scroll(self, dy: float) -> None:
        self.done.append(("scroll", dy))

    async def current(self) -> tuple[str, str]:
        return self.url, "Page"

    async def close(self) -> None:
        self.done.append(("close", None))


def make(tmp_path: Path, driver: FakeDriver) -> AgentBrowser:
    (tmp_path / "browsers" / "chromium_headless_shell-1" / "INSTALLATION_COMPLETE").mkdir(
        parents=True
    )
    return AgentBrowser(tmp_path, JobSupervisor(), driver=lambda _path: driver)


def test_only_public_addresses() -> None:
    assert public("93.184.216.34") and public("2606:4700::1111")
    for address in ("127.0.0.1", "10.0.0.1", "192.168.0.2", "169.254.169.254", "::1"):
        assert not public(address), address
    assert not public("100.100.1.1")  # tailnet
    assert not public("::ffff:127.0.0.1")


def test_the_proxy_refuses_this_mac_and_passes_the_rest() -> None:
    async def go() -> None:
        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            head = await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n" + head[:0] + b"ok")
            writer.close()

        site = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = site.sockets[0].getsockname()[1]

        async def ask(proxy: PublicProxy, request: str) -> bytes:
            address = await proxy.start()
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", int(address.rsplit(":")[-1])
            )
            writer.write(request.encode())
            answer = await asyncio.wait_for(reader.read(), 5)
            writer.close()
            await proxy.close()
            return answer

        get = f"GET http://127.0.0.1:{port}/ HTTP/1.1\r\nHost: x\r\n\r\n"
        assert b"403" in await ask(PublicProxy(), get)
        assert b"403" in await ask(PublicProxy(), f"CONNECT localhost:{port} HTTP/1.1\r\n\r\n")
        assert (await ask(PublicProxy(allowed=lambda _a: True), get)).endswith(b"ok")
        site.close()

    asyncio.run(go())


class Script:
    """A model that makes the given calls, one a turn."""

    def __init__(self, *calls: ToolCall) -> None:
        self.calls = list(calls)

    async def stream(self, messages: list[Msg], tools: Any) -> Any:
        calls = [self.calls.pop(0)] if self.calls else []
        yield Completion(text="", tool_calls=calls)


class Hooks:
    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []
        self.results: list[Any] = []

    async def before_call(self) -> None: ...
    async def usage(self, completion: Completion, asked: int | None = None) -> None: ...
    async def token(self, text: str) -> None: ...
    async def rewind(self, count: int) -> None: ...
    async def state(self, name: str, tool: str | None = None) -> None: ...

    async def step(self, kind: str, tool_name: str | None, args: Any = None, result: Any = None,
                   approval_id: str | None = None) -> None:  # fmt: skip
        if kind == "tool_result":
            self.results.append(result)

    async def approve(self, call: ToolCall, tool: ToolDef) -> bool:
        self.asked.append(dict(call.arguments))
        return False

    async def gate(self, call: ToolCall, tool: ToolDef, decision: Any) -> Any:
        return decision


def test_sending_is_asked_first_and_passwords_are_never_typed(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        ctx = ToolContext(None, None, "agent:argos", "s", browser=browser)  # type: ignore[arg-type]
        hooks = Hooks()
        calls = [
            ToolCall("1", "browser_open", {"url": "example.com"}),
            ToolCall("2", "browser_click", {"ref": "e1"}),
            ToolCall("3", "browser_click", {"ref": "e2", "target": "자세히 보기"}),
            ToolCall("4", "browser_type", {"ref": "e3", "text": "secret"}),
        ]
        await run_loop(Script(*calls), [], core_tools(), ctx, "auto_edit", hooks)  # type: ignore[arg-type]
        assert hooks.asked == [{"ref": "e2", "target": "과제 제출"}]
        assert driver.url == "https://example.com"
        assert driver.done == [("click", "e1")]
        assert "UNTRUSTED" in hooks.results[0]["page"]
        assert "password" in hooks.results[3]["error"]

    asyncio.run(go())


@pytest.mark.parametrize("name", ["browser_click", "browser_type"])
@pytest.mark.parametrize(
    ("since", "done"),
    [
        ("nothing", True),
        ("another page", False),
        ("the same address again", False),
        ("the address alone", False),
        ("the element's name", False),
        ("the element is gone", False),
    ],
)
def test_an_approval_is_for_one_element_of_one_page_load(
    tmp_path: Path, name: str, since: str, done: bool
) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        a, b = "https://a.example", "https://b.example"

        class Later(Hooks):
            """The user says yes, but not before something happened to the page."""

            async def approve(self, call: ToolCall, tool: ToolDef) -> bool:
                if since == "another page":  # another turn in this space opens it
                    await browser.use("r2", "open", lambda d: d.goto(b), space_id="s", opens=True)
                elif since == "the same address again":
                    await browser.use("r2", "open", lambda d: d.goto(a), space_id="s", opens=True)
                elif since == "the address alone":  # a page that swaps its content by script
                    driver.url = f"{a}/next"
                elif since == "the element's name":
                    driver.elements["e2"] = Element("계정 삭제", submits=True)
                elif since == "the element is gone":
                    del driver.elements["e2"]
                return True

        ctx = ToolContext(None, None, "agent:argos", "s", browser=browser)  # type: ignore[arg-type]
        hooks = Later()
        given = {"ref": "e2"} | ({"text": "안녕"} if name == "browser_type" else {})
        calls = [ToolCall("1", "browser_open", {"url": a}), ToolCall("2", name, given)]
        await run_loop(Script(*calls), [], core_tools(), ctx, "ask", hooks)  # type: ignore[arg-type]
        assert bool(driver.done) is done
        assert done or "changed after this action was asked for" in hooks.results[1]["error"]

    asyncio.run(go())


def test_a_screenshot_reaches_the_model_and_is_not_stored(tmp_path: Path) -> None:
    async def go() -> None:
        browser = make(tmp_path, FakeDriver())
        ctx = ToolContext(None, None, "agent:argos", "s", browser=browser)  # type: ignore[arg-type]
        hooks = Hooks()
        messages: list[Msg] = []
        opened = ToolCall("0", "browser_open", {"url": "example.com"})
        script = Script(opened, ToolCall("1", "browser_screenshot", {}))
        await run_loop(script, messages, core_tools(), ctx, "ask", hooks)  # type: ignore[arg-type]
        assert messages[-1].images == ["anBn"]
        assert "anBn" not in messages[-1].content and "_image" not in hooks.results[1]
        result = anthropic_messages(messages)[1][-1]["content"][0]
        assert result["content"][1]["source"]["data"] == "anBn"
        sent = openai_messages(messages)
        assert sent[-2]["role"] == "tool" and sent[-1]["role"] == "user"
        assert sent[-1]["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,anBn"
        names = {t.name for t in core_tools().specs(vision=False)}
        assert "browser_screenshot" not in names and "browser_read" in names

    asyncio.run(go())


def test_a_page_says_that_its_text_leaves_pictures_out(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        driver.shows = 2
        ctx = ToolContext(None, None, "agent:argos", "s", browser=make(tmp_path, driver))  # type: ignore[arg-type]
        for vision, told in ((True, True), (False, False)):
            hooks = Hooks()
            script = Script(ToolCall("0", "browser_open", {"url": "example.com"}))
            script.vision = vision  # pyright: ignore[reportAttributeAccessIssue]
            await run_loop(script, [], core_tools(), ctx, "ask", hooks)  # type: ignore[arg-type]
            note = hooks.results[0]["note"]
            assert "2 picture(s) in view" in note
            assert ("browser_screenshot" in note) is told  # never named to one without it

    asyncio.run(go())


def test_an_in_app_model_is_shown_a_screenshot_for_one_step(tmp_path: Path) -> None:
    async def go() -> None:
        browser = make(tmp_path, FakeDriver())
        ctx = ToolContext(None, None, "agent:argos", "s", browser=browser)  # type: ignore[arg-type]
        prompts: list[list[Msg]] = []

        class Looks:
            looks_once = True

            async def stream(self, messages: list[Msg], tools: Any) -> Any:
                prompts.append(list(messages))
                yield Completion(text="", tool_calls=steps.pop(0) if steps else [])

        look = ToolCall("1", "browser_screenshot", {})
        opened = ToolCall("0", "browser_open", {"url": "example.com"})
        read = ToolCall("3", "browser_read", {})
        steps = [[opened], [look, replace(look, id="2")], [read]]
        await run_loop(Looks(), [], core_tools(), ctx, "ask", Hooks())  # type: ignore[arg-type]
        assert [[len(m.images) for m in p if m.role == "tool"] for p in prompts] == [
            [],
            [0],
            [0, 0, 1],  # two in one step: the newer one
            [0, 0, 0, 0],
        ]
        shown, later = prompts[2][-1], prompts[3][-3]
        assert "browser_find" in shown.content and '"taken_at": "' in shown.content
        assert "no longer shown" not in shown.content
        # What was read of the result stays the start of the prompt: only a line follows.
        assert later.content.startswith(shown.content) and "no longer shown" in later.content

    asyncio.run(go())


def test_the_agent_waits_while_the_user_has_it(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        await browser.use("r", "open", lambda d: d.goto("https://a.example"), opens=True)
        await browser.input({"type": "click", "x": 1, "y": 2, "size": 1})  # not theirs: ignored
        browser.control(True)
        with pytest.raises(BrowserError):
            await browser.use("r", "read", lambda d: d.snapshot(), wait=0.05)
        await browser.input({"type": "click", "x": 3, "y": 4, "size": 1})
        waiting = asyncio.create_task(browser.use("r", "back", lambda d: d.back()))
        await asyncio.sleep(0.05)
        assert not waiting.done()
        browser.control(False)
        await waiting
        assert driver.done == [("mouse", (3.0, 4.0)), ("back", None)]
        await browser.close()
        assert browser.state()["open"] is False

    asyncio.run(go())


def test_a_step_that_waited_looks_again_whose_browser_it_is(tmp_path: Path) -> None:
    """An approved click waits for the page to be laid out at a new size, and the user takes
    over (or stops the run) meanwhile."""

    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        await browser.use("r", "open", lambda d: d.goto("https://a.example"), opens=True)
        laid_out = asyncio.Event()

        async def resize(height: int) -> str | None:
            await laid_out.wait()
            return "bmV3"

        driver.resize = resize
        acts: list[Callable[[Any], Any]] = [
            lambda d: d.click("e1"),
            lambda d: d.fill("e1", "x"),
            lambda d: d.back(),
        ]
        for act in acts:
            laid_out.clear()
            browser.resize(1800 if browser.height == 700 else 700)
            await asyncio.sleep(0)
            step = asyncio.create_task(browser.use("r", "step", act))
            stopped = asyncio.create_task(browser.use("r", "step", act))
            await asyncio.sleep(0)
            browser.control(True)
            stopped.cancel()
            laid_out.set()
            await asyncio.sleep(0.01)
            assert driver.done == [] and not step.done()
            assert stopped.cancelled()
            browser.control(False)
            await step
            assert len(driver.done) == 1  # once, after they handed it back
            driver.done.clear()

        # The user's own click waits the same way: not after they handed it back.
        browser.control(True)
        laid_out.clear()
        browser.resize(1000)
        await asyncio.sleep(0)
        late = asyncio.create_task(browser.input({"type": "key", "key": "Enter"}))
        await asyncio.sleep(0)
        browser.control(False)
        laid_out.set()
        await late
        assert driver.done == []

    asyncio.run(go())


def test_a_click_is_not_made_once_the_user_took_over(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        await browser.use("r", "open", lambda d: d.goto("https://a.example"), opens=True)
        asked = await driver.describe("e1")

        async def same(ref: str, asked: Element) -> bool:
            browser.control(True)  # while the step looks whether the button is still there
            return True

        driver.same = same
        ctx = cast(Any, SimpleNamespace(browser=browser, asked=asked))
        with pytest.raises(BrowserError, match="took over"):
            await _asked_for(ctx, driver, "e1")

    asyncio.run(go())


@pytest.mark.parametrize("act", ["click", "fill", "enter"])
def test_taking_over_cancels_the_step_under_way(tmp_path: Path, act: str) -> None:
    """The browser waits for a button or a field that can't be used yet; the user takes over
    meanwhile and uses the page they see."""

    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        await browser.use("r", "open", lambda d: d.goto("https://a.example"), opens=True)
        waits, usable = asyncio.Event(), asyncio.Event()

        async def step(d: Any) -> None:
            waits.set()
            await usable.wait()
            await (d.fill("e1", "x") if act == "fill" else getattr(d, act)("e1"))

        def size() -> int:
            frame = browser._frame  # pyright: ignore[reportPrivateUsage]
            return frame["size"] if frame else 0

        browser.look(browser.watch(), True, True)
        await asyncio.sleep(0)
        before = size()
        late = asyncio.create_task(browser.use("r", "step", step))
        await waits.wait()
        browser.control(True)
        sent: list[dict[str, Any]] = [
            {"type": "click", "x": 1, "y": 2, "size": before},
            {"type": "key", "key": "Enter"},
            {"type": "reload"},  # may send a form again
        ]
        users = [asyncio.create_task(browser.input(m)) for m in sent]
        await asyncio.sleep(0.01)
        usable.set()
        await asyncio.gather(*users)
        with pytest.raises(BrowserError, match="took over"):
            await late
        # Neither the step nor what the user did on the picture from before it ended.
        await browser.input({"type": "click", "x": 1, "y": 2, "size": before})
        await browser.input({"type": "text", "text": "y"})
        assert driver.done == []
        await browser.input({"type": "click", "x": 3, "y": 4, "size": size()})
        await browser.input({"type": "text", "text": "y"})
        assert driver.done == [("mouse", (3.0, 4.0)), ("text", "y")]

        # The toolbar's own way out takes one press.
        browser.control(False)
        waits.clear()
        usable.clear()
        late = asyncio.create_task(browser.use("r", "step", step))
        await waits.wait()
        browser.control(True)
        await browser.input({"type": "back"})
        with pytest.raises(BrowserError, match="took over"):
            await late
        assert driver.done[2:] == [("back", None)]

        # A stopped run is still a stopped run, whoever has the browser.
        browser.control(False)
        waits.clear()
        usable.clear()
        stopped = asyncio.create_task(browser.use("r", "step", step))
        await waits.wait()
        stopped.cancel()
        browser.control(True)
        with pytest.raises(asyncio.CancelledError):
            await stopped

    asyncio.run(go())


def test_the_page_follows_the_panel_but_never_during_a_step(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        browser.resize(1200.4)  # before a page is open: the size it opens with
        await asyncio.sleep(0)

        async def step(_: Any) -> None:
            for height in (900, 5000, 1300):  # still being dragged
                browser.resize(height)
                await asyncio.sleep(0.01)
            assert driver.sizes == [1200]

        await browser.use(None, "누르는 중", step, opens=True)
        await asyncio.sleep(0.01)
        assert driver.sizes == [1200, 1300]
        assert browser.state()["height"] == 1300
        browser.resize(10)
        await asyncio.sleep(0.01)
        await browser.close()
        assert browser.state()["height"] == 700  # the last size stays

    asyncio.run(go())


def test_a_click_counts_only_on_a_picture_of_the_page_as_it_is(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        await browser.use("r", "open", lambda d: d.goto("https://a.example"), opens=True)
        browser.control(True)
        screen = browser.watch()
        browser.look(screen, True, True)
        await asyncio.sleep(0)

        def shown() -> list[int]:
            found = [screen.get_nowait() for _ in range(screen.qsize())]
            return [m["size"] for m in found if m["type"] in ("frame", "pointer")]

        async def press(size: int) -> list[tuple[str, Any]]:
            driver.done.clear()
            await browser.input({"type": "click", "x": 5, "y": 6, "size": size})
            await browser.input({"type": "compose", "text": "비밀"})
            await browser.input({"type": "text", "text": "비밀"})
            await browser.input({"type": "key", "key": "Enter"})
            await browser.input({"type": "scroll", "dy": 9, "size": size})
            return list(driver.done)

        [old] = shown()
        typed = [("compose", "비밀"), ("text", "비밀"), ("key", "Enter")]
        everything = [("mouse", (5.0, 6.0)), *typed, ("scroll", 9.0)]
        assert await press(old) == everything

        # Pressed while the page is laid out anew, on the picture from before.
        laid_out = asyncio.Event()

        async def resize(height: int) -> str | None:
            await laid_out.wait()
            return "bmV3"

        driver.resize = resize
        browser.resize(1000)
        await asyncio.sleep(0)
        late = asyncio.create_task(press(old))
        await asyncio.sleep(0)
        driver.on_frame("b2xk", 700)  # still the old size
        driver.on_frame("b2xk", 1000)  # the new size, not laid out for it yet
        laid_out.set()
        assert await late == []
        stale, torn, new = shown()
        assert stale == torn != old and new not in (stale, old)
        assert await press(stale) == []
        assert await press(new) == everything
        browser.point(1, 2)
        assert shown() == [new]

        # Back to the first size: a picture from then still does not count.
        browser.resize(700)
        await asyncio.sleep(0.01)
        assert await press(old) == []
        # Another page: what is typed belongs to it, not to the missed click.
        await browser.input({"type": "goto", "url": "b.example"})
        await browser.input({"type": "text", "text": "안녕"})
        assert driver.done == [("text", "안녕")]

        # A browser opened anew is another page too.
        await browser.close()
        browser.control(True)
        await browser.input({"type": "goto", "url": "c.example"})
        assert await press(new) == []

    asyncio.run(go())


def test_a_tall_screenshot_costs_no_more_than_a_picture_is_counted_for() -> None:
    def shot(height: int) -> bytes:
        out = io.BytesIO()
        Image.new("RGB", (WIDTH, height)).save(out, "JPEG")
        return out.getvalue()

    assert shrink(shot(700)) == shot(700)
    with Image.open(io.BytesIO(shrink(shot(HEIGHT[1])))) as small:
        assert small.width * small.height / 750 <= PICTURE
        assert abs(small.height / small.width - HEIGHT[1] / WIDTH) < 0.01


def test_without_the_download_it_says_so(tmp_path: Path) -> None:
    async def go() -> None:
        browser = AgentBrowser(tmp_path, JobSupervisor(), driver=lambda _p: FakeDriver())
        with pytest.raises(BrowserError, match="not downloaded"):
            await browser.use("r", "x", lambda d: d.snapshot(), opens=True)

    asyncio.run(go())


def test_the_screen_and_takeover_over_the_socket(settings: Settings, tmp_path: Path) -> None:
    async def refuse(url: str) -> None:
        raise RuntimeError(url)

    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        driver = FakeDriver()
        browser = app.state.browser
        (browser.browsers / "chromium_headless_shell-1" / "INSTALLATION_COMPLETE").mkdir(
            parents=True
        )
        browser.make_driver = lambda _path: driver  # pyright: ignore[reportUnknownLambdaType]
        assert client.get("/api/v1/browser").json()["installed"] is True
        with client.websocket_connect("/ws/browser") as socket:
            assert socket.receive_json()["open"] is False
            socket.send_json({"type": "look", "picture": True})
            socket.send_json({"type": "control", "on": True})
            assert socket.receive_json()["controlled"] is True
            socket.send_json({"type": "goto", "url": "example.com", "space_id": "s"})
            assert socket.receive_json() == {"type": "frame", "data": "Zm9v", "size": 2}
            shown = socket.receive_json()
            assert shown["url"] == "https://example.com"
            assert shown["space_id"] == "s"  # opened by hand: shown where they were
            assert (shown["can_back"], shown["can_forward"]) == (True, False)
            for kind in ("back", "forward", "reload"):
                socket.send_json({"type": kind})
                socket.receive_json()
            assert driver.done == [("back", None), ("forward", None), ("reload", None)]
            driver.goto = refuse
            socket.send_json({"type": "goto", "url": "no such place"})
            assert socket.receive_json()["problem"]
            socket.send_json({"type": "reload"})
            assert socket.receive_json()["problem"] == ""
        assert client.delete("/api/v1/browser").json()["open"] is False
        assert browser.state()["controlled"] is False


def test_a_model_without_pictures_is_asked_again_without_them() -> None:
    sent: list[list[dict[str, Any]]] = []

    async def chunks() -> Any:
        return
        yield

    async def create(**params: Any) -> Any:
        sent.append(params["messages"])
        if len(sent) == 1:
            request = httpx2.Request("POST", "http://127.0.0.1/v1/chat/completions")
            raise openai.BadRequestError(
                "no image input", response=httpx2.Response(400, request=request), body=None
            )
        return chunks()

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    llm = OpenAIChatLLM(client, "m")  # type: ignore[arg-type]
    asyncio.run(complete(llm, [Msg("tool", "shot", tool_call_id="1", images=["anBn"])]))
    assert len(sent[0]) == 2 and len(sent[1]) == 1
    assert "could not be shown" in sent[1][0]["content"]


def test_a_cut_page_says_so_and_can_be_searched(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        filler = "\n".join(f'  - link "a \\"b\\" {i}" [ref=e{i}]' for i in range(2000))
        driver.page = f'- main:\n{filler}\n  - text: the needle\n- link "Menu" [ref=e9]'
        ctx = ToolContext(None, None, "agent:argos", "s", browser=make(tmp_path, driver))  # type: ignore[arg-type]
        hooks = Hooks()
        messages: list[Msg] = []
        calls = [
            ToolCall("1", "browser_open", {"url": "example.com"}),
            ToolCall("2", "browser_find", {"words": "needle"}),
            ToolCall("3", "browser_find", {"words": "zebra"}),
            ToolCall("4", "browser_read", {"whole": True}),
        ]
        await run_loop(Script(*calls), messages, core_tools(), ctx, "ask", hooks)  # type: ignore[arg-type]
        opened, found, nothing, whole = hooks.results
        assert opened["truncated"] and "needle" not in opened["page"]
        assert "NOT read" in opened["note"] and "browser_find" in opened["note"]
        assert opened["view"] == "main content" and whole["view"] == "whole page"
        assert found["found"] and "the needle" in found["page"] and "UNTRUSTED" in found["page"]
        assert nothing["found"] is False and "page" not in nothing and "None of" in nothing["note"]
        # It reaches the model whole: the loop's own limit would cut it without a word.
        sent = [m.content for m in messages if m.role == "tool"]
        assert max(map(len, sent)) < MAX_RESULT_CHARS and "NOT read" in sent[0]

    asyncio.run(go())


def test_a_failed_click_says_why_and_not_to_repeat_it() -> None:
    log = (
        "Locator.click: Timeout 10000ms exceeded.\nCall log:\n"
        '\x1b[2m  - waiting for locator("aria-ref=e7")\x1b[22m\n'
        "  - attempting click action\n    - scrolling into view if needed\n"
        '    - <div class="modal">쿠키 동의</div> intercepts pointer events\n'
        "  - retrying click action\n"
        '    - <div class="modal">쿠키 동의</div> intercepts pointer events\n'
    )
    said = explain(Exception(log))
    assert "Timeout 10000ms" in said and said.count("intercepts pointer events") == 1
    assert "waiting for" not in said and "\x1b" not in said and "another way" in said
    assert explain(Exception("net::ERR_NAME_NOT_RESOLVED")).endswith("net::ERR_NAME_NOT_RESOLVED")
    assert explain(ValueError()).endswith("ValueError")


def test_a_side_that_already_hung_up_ends_the_pipe_quietly() -> None:
    """uvloop (the server's loop) raises RuntimeError, not OSError, on a closed transport."""

    async def run() -> None:
        async def serve(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        _, gone = await asyncio.open_connection(*server.sockets[0].getsockname())
        gone.transport.abort()
        await asyncio.sleep(0.05)
        for data in (b"", b"late bytes"):
            reader = asyncio.StreamReader()
            reader.feed_data(data)
            reader.feed_eof()
            await browser_proxy._pipe(reader, gone)  # pyright: ignore[reportPrivateUsage]
        server.close()

    uvloop.run(run())


def test_what_the_agent_does_is_said_with_the_names_on_the_page(tmp_path: Path) -> None:
    async def go() -> None:
        browser = make(tmp_path, FakeDriver())
        said: list[str] = []
        use = browser.use

        async def note(run_id: Any, action: str, *args: Any, **kwargs: Any) -> Any:
            said.append(action)
            return await use(run_id, action, *args, **kwargs)

        browser.use = note  # type: ignore[method-assign]
        ctx = ToolContext(None, None, "agent:argos", "s", browser=browser)  # type: ignore[arg-type]
        script = Script(
            ToolCall("0", "browser_open", {"url": "example.com/a?b=c"}),
            ToolCall("1", "browser_find", {"words": "EPS"}),
            ToolCall("2", "browser_click", {"ref": "e1"}),
            ToolCall("3", "browser_type", {"ref": "e1", "text": "secret"}),
        )
        await run_loop(script, [], core_tools(), ctx, "full_auto", Hooks())  # type: ignore[arg-type]
        assert said == [
            "example.com 여는 중",
            "페이지에서 'EPS' 찾는 중",
            "'자세히 보기' 누르는 중",
            "'자세히 보기'에 입력하는 중",
        ]

    asyncio.run(go())


SEARCH = Element("검색어 입력", search=True)


def run_calls(
    browser: AgentBrowser, *calls: tuple[str, dict[str, Any]], hooks: Hooks | None = None
) -> tuple[Hooks, str]:
    async def go() -> tuple[Hooks, str]:
        told = hooks or Hooks()
        ctx = ToolContext(None, None, "agent:argos", "s", browser=browser)  # type: ignore[arg-type]
        made = [ToolCall(str(i), name, args) for i, (name, args) in enumerate(calls)]
        result = await run_loop(Script(*made), [], core_tools(), ctx, "auto_edit", told)  # type: ignore[arg-type]
        return told, result.text

    return asyncio.run(go())


OPEN = ("browser_open", {"url": "https://a.example/"})


def test_a_search_is_not_asked_and_other_enters_are(tmp_path: Path) -> None:
    driver = FakeDriver()
    driver.elements |= {
        "e4": SEARCH,
        "e5": Element("댓글"),
        "e6": Element("검색", submits=True, search=True),
    }
    hooks, _ = run_calls(
        make(tmp_path, driver),
        OPEN,
        ("browser_type", {"ref": "e4", "text": "헤럴드", "submit": True}),
        ("browser_click", {"ref": "e6"}),
        ("browser_type", {"ref": "e5", "text": "안녕"}),
        ("browser_type", {"ref": "e5", "text": "안녕", "submit": True}),
        ("browser_type", {"ref": "e3", "text": "secret", "submit": True}),
    )
    assert driver.done == [("fill", "헤럴드"), ("enter", "e4"), ("click", "e6"), ("fill", "안녕")]
    assert hooks.asked == [{"ref": "e5", "text": "안녕", "submit": True, "target": "댓글"}]
    assert "password" in hooks.results[-1]["error"]


def test_enter_is_not_pressed_in_a_field_that_typing_changed(tmp_path: Path) -> None:
    class Turns(FakeDriver):
        async def fill(self, ref: str, text: str) -> None:
            await super().fill(ref, text)
            self.elements[ref] = Element("검색어 입력")  # not a search any more

    driver = Turns()
    driver.elements["e4"] = SEARCH
    typed = ("browser_type", {"ref": "e4", "text": "헤럴드", "submit": True})
    hooks, _ = run_calls(make(tmp_path, driver), OPEN, typed)
    assert driver.done == [("fill", "헤럴드")]
    assert "Enter was not pressed" in hooks.results[-1]["error"]


def opened(driver: FakeDriver, tmp_path: Path, *urls: str) -> tuple[Hooks, str]:
    return run_calls(make(tmp_path, driver), *[("browser_open", {"url": u}) for u in urls])


def test_guessing_addresses_is_refused_and_the_run_goes_on(tmp_path: Path) -> None:
    driver = FakeDriver()
    guesses = [f"https://a.example/search?query={i}" for i in range(5)]
    driver.gone = set(guesses)
    front = "https://a.example/"
    hooks, text = opened(driver, tmp_path, *guesses, front, "https://a.example/1")
    first = hooks.results[0]
    assert first["status"] == 404 and "does not exist" in first["error"]
    assert f"({front})" in first["error"] and "page" in first
    for refused in hooks.results[3:5]:
        assert "not opened" in refused["error"] and front in refused["error"]
        assert "status" not in refused
    assert driver.loads == 5  # three guesses, the front page and, after it, another
    assert not any("error" in r for r in hooks.results[5:]) and len(hooks.results) == 7
    assert not text  # nothing said that the run was stopped


@pytest.mark.parametrize(
    ("leads", "refused"),
    [("", [6, 7]), ("https://a.example:81/news", [])],  # where the press leads
)
def test_only_a_page_that_opens_starts_the_count_again(
    tmp_path: Path, leads: str, refused: list[int]
) -> None:
    class Site(FakeDriver):
        async def click(self, ref: str) -> tuple[float, float] | None:
            self.url = leads or self.url
            return await super().click(ref)

    driver = Site()
    urls = [f"https://a.example:81/{i}" for i in range(5)]
    driver.gone = set(urls)
    calls: list[tuple[str, dict[str, Any]]] = [("browser_open", {"url": u}) for u in urls]
    calls.insert(1, ("browser_read", {}))
    calls.insert(3, ("browser_click", {"ref": "e1"}))
    calls.insert(5, ("browser_back", {}))
    hooks, _ = run_calls(make(tmp_path, driver), *calls)
    errors = [str(r.get("error", "")) for r in hooks.results]
    assert all("https://a.example:81/)" in e for e in errors if e)
    assert [i for i, e in enumerate(errors) if "not opened" in e] == refused


def test_a_front_page_that_refuses_starts_the_count_again(tmp_path: Path) -> None:
    class Site(FakeDriver):
        async def goto(self, url: str) -> int | None:
            await super().goto(url)
            return 404 if "dead" in url else 403

    dead = [f"https://a.example/dead{i}" for i in range(4)]
    driver = Site()
    hooks, _ = opened(driver, tmp_path, *dead[:3], "https://a.example/", dead[3])
    assert driver.loads == 5 and hooks.results[-1]["status"] == 404
    assert "warning" in hooks.results[3]


@pytest.mark.parametrize(
    "urls",
    [
        # Links the user wants checked, some of them dead.
        [f"https://a.example/{x}" for x in ("1", "dead2", "3", "dead4", "5", "dead6", "7", "8")],
        [f"https://a.example/{'dead' if i in (3, 9, 14) else 'p'}{i}" for i in range(20)],
        # Blogs that share a domain.
        [*(f"https://{x}.tistory.com/dead" for x in "abc"), "https://d.tistory.com/1"],
        # Files, which are there.
        [*(f"https://arxiv.org/pdf/{i}.pdf" for i in range(4)), "https://arxiv.org/abs/4"],
    ],
)
def test_dead_links_and_files_in_honest_work_stop_nothing(tmp_path: Path, urls: list[str]) -> None:
    class Site(FakeDriver):
        async def goto(self, url: str) -> int | None:
            await super().goto(url)
            if url.endswith(".pdf"):
                raise BrowserError("this address is a file")
            return 404 if "dead" in url else 200

    driver = Site()
    hooks, text = opened(driver, tmp_path, *urls)
    assert driver.loads == len(hooks.results) == len(urls) and not text


CHROMIUM = Path.home() / "Library/Caches/ms-playwright"
FIELD = "<input id=x type=search name=q placeholder=검색>"
# #x: the field, #y: the button. The user is asked about both, or about neither.
SEARCHES = {
    "naver.com": (
        "<form role=search action=/search.naver><input type=hidden name=where value=nex>"
        "<input id=x type=search name=query placeholder='검색어를 입력해 주세요.'>"
        "<button id=y> 검색 </button><button>AI 검색</button></form>"
    ),
    "news.naver.com": (
        "<form role=search><input id=x type=search placeholder='뉴스 검색'>"
        "<button type=button>입력 내용 삭제</button><button id=y>뉴스검색</button></form>"
    ),
    "google.com": (
        "<form role=search action=/search><textarea id=x name=q aria-label=검색></textarea>"
        "<input id=y type=submit value='Google 검색'>"
        "<input type=submit value='Feeling Lucky'></form>"
    ),
    "youtube.com": (
        "<div role=search><form><input id=x name=search_query placeholder=검색></form></div>"
    ),
    "wikipedia.org": (
        "<div role=search><form action=/w/index.php>"
        "<input id=x type=search name=search placeholder='Search Wikipedia'>"
        "<button id=y>Search</button><input type=hidden name=title value=Special:Search>"
        "</form></div>"
    ),
    "finance.yahoo.com": (
        "<form role=search action=/lookup><button type=button>Clear</button>"
        "<input id=x type=search name=p placeholder='Search for news, tickers or companies'>"
        "<button id=y aria-label=Search></button><input type=hidden name=fr value=finance>"
        "</form>"
    ),
    "github.com": (
        "<div role=dialog aria-labelledby=t><h1 id=t>Quick search</h1>"
        "<input id=x aria-label='Search or jump to' placeholder='Search or jump to...'></div>"
    ),
    "an icon": f"<form role=search>{FIELD}<button id=y><svg></svg></button></form>",
    "a label": "<form><label>찾기 <input id=x></label><button id=y>찾기</button></form>",
    "no landmark": f"<form action=/find>{FIELD}<button id=y>검색</button></form>",
    # A field named like a property of the form does not hide it.
    "named method": f"<form role=search>{FIELD}<input type=hidden name=method value=post></form>",
}
OTHERS = {
    "키워드 알림": (
        "<h2>키워드 알림</h2><form action=/keywords>"
        "<input id=x name=keyword placeholder='알림 받을 키워드'><button id=y>추가</button>"
        "</form>"
    ),
    "비밀번호 찾기": (
        "<h2>비밀번호 찾기</h2><form action=/member/pw_search>"
        "<input id=x name=userid title='비밀번호 찾기 아이디'><button id=y>다음</button>"
        "</form>"
    ),
    "연구 참여": (
        "<form action=/research/participant><input id=x name=research_name placeholder=이름>"
        "<button id=y>참여하기</button></form>"
    ),
    "join our research": (
        "<form action=/research/join><input id=x name=researcher placeholder='Your research "
        "name'><button id=y>Join</button></form>"
    ),
    "문서 공유": (
        "<form><input id=x type=search placeholder='사용자 검색'><button id=y>공유</button></form>"
    ),
    "vote": (
        "<form><input id=x type=search placeholder='Search candidates'><button id=y>Vote"
        "</button></form>"
    ),
    "후원": (
        "<form><input id=x type=search placeholder='단체 검색'>"
        "<input type=number value=50000><button id=y>후원하기</button></form>"
    ),
    "후원, 검색 버튼": (
        f"<form role=search>{FIELD}<input type=number value=5><button id=y>검색</button></form>"
    ),
    "멤버 추가": (
        "<div role=dialog><h2>멤버 추가</h2>"
        "<input id=x type=search placeholder='이름으로 검색'></div>"
    ),
    "멤버 추가, named": (
        "<div role=dialog aria-label='멤버 추가'><div role=search>"
        "<input id=x type=search placeholder='이름으로 검색'></div></div>"
    ),
    "상담 채팅": (
        "<form action=/chat/query><textarea id=x name=query placeholder='메시지를 "
        "입력하세요'></textarea><button id=y><svg></svg></button></form>"
    ),
    "상담 채팅, labelled": (
        "<form action=/chat/query><textarea id=x name=query placeholder='메시지를 "
        "입력하세요'></textarea><button id=y aria-label='보내기 아이콘'></button></form>"
    ),
    "ask our team": (
        "<form action=/query><textarea id=x name=query placeholder='Type your question'>"
        "</textarea><button id=y>Ask</button></form>"
    ),
    "Q&A board": (
        "<form action=/queries/new><textarea id=x name=query placeholder='Your query'>"
        "</textarea><button id=y>Go</button></form>"
    ),
    "hidden order": (
        "<form action=/list><input type=hidden name=mode value=order>"
        "<input id=x type=search name=q placeholder=상품><button id=y>검색</button></form>"
    ),
    "newsletter": (
        "<form action=/newsletter><input id=x name=email placeholder='이메일 주소'>"
        "<button id=y>받기</button></form>"
    ),
    "newsletter in a search landmark": (
        "<div role=search><form><input id=x name=contact placeholder=이메일>"
        "<button id=y>받기</button></form></div>"
    ),
    "login name": "<form action=/login><input id=x name=username><button id=y>다음</button></form>",
    "address bar": (
        "<form action=/go><input id=x name=url placeholder='Search or enter address'>"
        "<button id=y>Go</button></form>"
    ),
    "comment": (
        "<form action=/search/comments><textarea id=x name=query placeholder='댓글 달기'>"
        "</textarea></form>"
    ),
    "chat without a form": "<input id=x placeholder='메시지 입력'>",
    "posts": f"<form method=post role=search>{FIELD}<button id=y>검색</button></form>",
    "posts, hidden": (
        f"<form role=search method=post><input type=hidden name=method value=get>{FIELD}</form>"
    ),
    "the button posts": (
        f"<form role=search>{FIELD}<button id=y formmethod=post>검색</button></form>"
    ),
    "the button goes elsewhere": (
        f"<form role=search>{FIELD}<button id=y formaction=/pay>검색</button></form>"
    ),
    "password": f"<form role=search>{FIELD}<input type=password><button id=y>검색</button></form>",
    "e-mail": f"<form role=search>{FIELD}<input type=email><button id=y>검색</button></form>",
    "a message too": (
        f"<form role=search>{FIELD}<textarea></textarea><button id=y>검색</button></form>"
    ),
    "a date too": f"<form role=search>{FIELD}<input type=date><button id=y>검색</button></form>",
    # The user can't see that these search. A name alone is not enough, however likely.
    "name alone": (
        "<form action=/search><input id=x name=q><button id=y aria-label=Search></button></form>"
    ),
    "no button, no landmark": f"<form action=/search>{FIELD}</form>",
    "a rich text field": (
        "<div role=search><div id=x role=searchbox contenteditable>검색</div></div>"
    ),
}
# Buttons in a search form that do something else, or may: they speak of a search, and more.
NO_SEARCH_BUTTONS = [
    "<button id=y>검색 기록 삭제</button>",
    "<button id=y>최근 검색어 전체 삭제</button>",
    "<button id=y>Delete search history</button>",
    "<button id=y>Save search</button>",
    "<button id=y>이 검색 알림 신청</button>",
    "<button id=y>검색 광고 결제</button>",
    "<button id=y aria-label='검색 결과 추가'>+</button>",
    "<button id=y aria-label='검색 결과 삭제'>검색</button>",
    "<button id=y aria-label=검색>검색 저장</button>",
    "<button id=y><img alt='검색 기록 삭제'></button>",
    "<button id=y><svg><title>Delete</title></svg></button>",
    "<input id=y type=submit value='검색어 저장'>",
    "<button id=y>검색어</button>",
    "<button id=y>주문검색</button>",  # one word, but a risky one
]


@pytest.mark.skipif(
    not list(CHROMIUM.glob("chromium_headless_shell-*")), reason="needs Playwright's Chromium"
)
def test_what_counts_as_a_search_on_a_real_page() -> None:
    async def empty(route: Any) -> None:
        await route.fulfill(body="")

    async def go() -> None:
        driver = PlaywrightDriver(CHROMIUM)
        await driver.start(lambda _d, _h: None, HEIGHT[0], lambda _on: None)
        try:
            page = driver._page  # pyright: ignore[reportPrivateUsage]
            # A button may have the site's name before the word.
            await page.route("**/*", empty)
            await page.goto("https://www.google.com/")
            pages = [(name, html, "xy") for name, html in SEARCHES.items()]
            pages += [(name, html, "") for name, html in OTHERS.items()]
            for button in NO_SEARCH_BUTTONS:
                # Enter presses the form's first button.
                pages.append((button, f"<form role=search>{FIELD}{button}</form>", ""))
                after = f"<form role=search>{FIELD}<button>검색</button>{button}</form>"
                pages.append((f"second {button}", after, "x"))
            wrong: list[str] = []
            for name, html, searches in pages:
                await page.set_content(html)
                for box in await page.query_selector_all("#x, #y"):
                    which = await box.get_attribute("id")
                    if (await box.evaluate(_DESCRIBE, RISKY.pattern))["search"] is not (
                        which in searches
                    ):
                        wrong.append(f"{name} {which}")
            assert not wrong
        finally:
            await driver.close()

    asyncio.run(go())


@pytest.mark.skipif(
    not list(CHROMIUM.glob("chromium_headless_shell-*")), reason="needs Playwright's Chromium"
)
def test_a_file_is_no_missing_address() -> None:
    async def go() -> None:
        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.readuntil(b"\r\n\r\n")
            body = b"%PDF-1.4\n%%EOF"
            head = (
                f"HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\nContent-Length: {len(body)}"
            )
            writer.write(head.encode() + b"\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
            writer.close()

        site = await asyncio.start_server(serve, "127.0.0.1", 0)
        driver = PlaywrightDriver(CHROMIUM)
        driver._proxy = PublicProxy(allowed=lambda _a: True)  # pyright: ignore[reportPrivateUsage]
        await driver.start(lambda _d, _h: None, HEIGHT[0], lambda _on: None)
        try:
            port = site.sockets[0].getsockname()[1]
            with pytest.raises(BrowserError, match=r"a file \(application/pdf\)"):
                await driver.goto(f"http://127.0.0.1:{port}/a.pdf")
        finally:
            await driver.close()
            site.close()

    asyncio.run(go())


def test_pictures_that_cannot_be_counted_do_not_fail_a_click_that_worked(tmp_path: Path) -> None:
    class Leaving:  # the page goes elsewhere by itself just after the click
        async def evaluate(self, script: str) -> int:
            raise RuntimeError("Execution context was destroyed")

    driver = PlaywrightDriver(tmp_path)
    driver._page = Leaving()  # pyright: ignore[reportPrivateUsage]
    assert asyncio.run(driver.pictures()) == 0


def test_a_cancelled_browser_download_leaves_no_browser(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Playwright's driver, played by a shell script that never ends, was unpacking."""
    script = tmp_path / "install.sh"
    script.write_text(
        'touch "$TMPDIR/archive.zip"\n'
        'mkdir -p "$PLAYWRIGHT_BROWSERS_PATH/chromium_headless_shell-9"\n'
        'echo "$TMPDIR"\nexec sleep 60\n'
    )
    monkeypatch.setattr(
        "playwright._impl._driver.compute_driver_executable", lambda: ("/bin/sh", str(script))
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:

        def job() -> dict[str, Any]:
            return next(j for j in client.get("/api/v1/jobs").json() if j["ref"] == "browser")

        def until(done: Callable[[], Any]) -> None:
            for _ in range(500):
                if done():
                    return
                time.sleep(0.01)
            raise AssertionError

        client.post("/api/v1/browser/install")
        until(lambda: job()["log"])
        scratch = Path(job()["log"][0])
        assert (scratch / "archive.zip").exists()
        assert client.post(f"/api/v1/jobs/{job()['id']}/cancel").status_code == 202
        until(lambda: job()["status"] == "cancelled")
        state = client.get("/api/v1/browser").json()
        assert not state["installing"] and not state["installed"] and not scratch.exists()


class SlowDriver(FakeDriver):
    """Its first click takes until `go`: what is sent meanwhile waits."""

    def __init__(self) -> None:
        super().__init__()
        self.busy, self.go = threading.Event(), threading.Event()

    async def mouse(self, x: float, y: float) -> None:
        await super().mouse(x, y)
        self.busy.set()
        await asyncio.to_thread(self.go.wait, 5)


@pytest.fixture
def slow(settings: Settings) -> Iterator[tuple[TestClient, AgentBrowser, SlowDriver]]:
    """A page the user has, in the middle of a click."""
    (settings.data_dir / "browsers/chromium_headless_shell-1/INSTALLATION_COMPLETE").mkdir(
        parents=True
    )
    app, driver = create_app(settings), SlowDriver()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        app.state.browser.make_driver = lambda _path: driver  # pyright: ignore[reportUnknownLambdaType]
        yield client, app.state.browser, driver
        driver.go.set()


START: list[dict[str, Any]] = [
    {"type": "control", "on": True},
    {"type": "goto", "url": "a.example"},
    {"type": "click", "x": 1, "y": 1, "size": 1},
]


def settled(what: Callable[[], bool]) -> None:
    until = time.monotonic() + 5
    while not what():
        assert time.monotonic() < until
        time.sleep(0.005)


def test_scrolls_that_wait_become_one_and_keep_their_place(slow: Any) -> None:
    client, _browser, driver = slow

    def scroll(dy: Any, size: int = 1) -> dict[str, Any]:
        return {"type": "scroll", "dy": dy, "size": size}

    with client.websocket_connect("/ws/browser") as socket:
        for message in START:
            socket.send_json(message)
        assert driver.busy.wait(5)
        for message in [
            *[scroll(10)] * 5,
            {"type": "key", "key": "Tab"},
            scroll(1),
            scroll("no number"),
            scroll(2),
            {"type": "text", "text": "a"},
            scroll(7),
            scroll(100, size=9),  # on a picture of before: dropped, and never added to another
            scroll(8),
            scroll(-3),  # the other way: at the end of a page 8 is not 8
            {"type": "back"},
            scroll(4),
        ]:
            socket.send_json(message)
        time.sleep(0.05)
        driver.go.set()
        settled(lambda: ("scroll", 4) in driver.done)
    assert driver.done[1:] == [
        ("scroll", 50),
        ("key", "Tab"),
        ("scroll", 3),
        ("text", "a"),
        ("scroll", 7),
        ("scroll", 8),
        ("scroll", -3),
        ("back", None),
        ("scroll", 4),
    ]


@pytest.mark.parametrize("by", ["another screen", "closing the page"])
def test_nothing_that_waited_is_done_once_the_browser_was_handed_back(slow: Any, by: str) -> None:
    client, browser, driver = slow
    with (
        client.websocket_connect("/ws/browser") as socket,
        client.websocket_connect("/ws/browser") as other,
    ):
        for message in START:
            socket.send_json(message)
        assert driver.busy.wait(5)
        socket.send_json({"type": "text", "text": "old"})
        socket.send_json({"type": "key", "key": "Enter"})
        time.sleep(0.05)
        if by == "another screen":
            other.send_json({"type": "control", "on": False})
        else:
            client.delete("/api/v1/browser")
        settled(lambda: not browser.controlled)
        # Taken again before the click is over: that does not bring the old ones back.
        other.send_json({"type": "control", "on": True})
        settled(lambda: browser.controlled)
        other.send_json({"type": "goto", "url": "b.example"})
        driver.go.set()
        other.send_json({"type": "text", "text": "new"})
        settled(lambda: ("text", "new") in driver.done)
        time.sleep(0.05)
        assert [d for d in driver.done if d[0] in ("text", "key")] == [("text", "new")]


def test_what_one_screen_sends_around_its_own_hand_back_keeps_its_order(slow: Any) -> None:
    client, browser, driver = slow
    with client.websocket_connect("/ws/browser") as socket:
        for message in [
            *START,
            {"type": "text", "text": "a"},
            {"type": "control", "on": False},
            {"type": "text", "text": "nobody's"},
            {"type": "control", "on": True},
            {"type": "text", "text": "b"},
        ]:
            socket.send_json(message)
        assert driver.busy.wait(5)
        driver.go.set()
        settled(lambda: ("text", "b") in driver.done)
        assert driver.done[1:] == [("text", "a"), ("text", "b")]
        driver.busy.clear()
        driver.go.clear()
        socket.send_json(START[2])
        assert driver.busy.wait(5)
        socket.send_json({"type": "text", "text": "last"})
        socket.close()
        time.sleep(0.05)
        assert browser.controlled
        driver.go.set()
        settled(lambda: not browser.controlled)
        # What was typed before the panel closed counts; then the browser is the agent's.
        assert driver.done[-1] == ("text", "last")


def test_a_scroll_tells_the_screens_only_what_changed(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        browser.control(True)
        await browser.input({"type": "goto", "url": "a.example"})
        screen = browser.watch()
        while not screen.empty():
            screen.get_nowait()
        await browser.input({"type": "scroll", "dy": 5, "size": 1})
        assert driver.done == [("scroll", 5.0)] and screen.empty()
        driver.url = "https://a.example/2"  # the next article, as some pages do
        await browser.input({"type": "scroll", "dy": 5, "size": 1})
        assert screen.get_nowait()["url"] == "https://a.example/2"

    asyncio.run(go())


def test_of_a_syllable_that_grows_while_it_waits_the_last_counts(slow: Any) -> None:
    client, browser, driver = slow
    with client.websocket_connect("/ws/browser") as socket:
        for message in START:
            socket.send_json(message)
        assert driver.busy.wait(5)
        for kind, text in [
            *[("compose", t) for t in ("ㄱ", "가", "갑", "값")],
            ("text", "값"),
            *[("compose", t) for t in ("ㅇ", "이")],
            ("text", "이"),
            ("compose", "ㅋ"),
            ("compose", ""),  # given up
        ]:
            socket.send_json({"type": kind, "text": text, "space_id": "s2"})
        time.sleep(0.05)
        driver.go.set()
        settled(lambda: ("compose", "") in driver.done)
    assert driver.done[1:] == [
        ("compose", "값"),
        ("text", "값"),
        ("compose", "이"),
        ("text", "이"),
        ("compose", ""),
    ]
    assert "s2" in browser.sources  # like any typing


def test_what_was_being_composed_is_finished_before_anything_else(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        browser.control(True)
        await browser.input({"type": "goto", "url": "a.example"})

        async def send(*messages: tuple[str, str]) -> list[tuple[str, Any]]:
            driver.done.clear()
            for kind, what in messages:
                await browser.input({"type": kind, "text": what, "key": what, "dy": 1, "size": 1})
            return list(driver.done)

        # A scroll leaves it alone, and finished text takes its place.
        told = [("compose", "하"), ("scroll", ""), ("text", "한"), ("key", "Tab")]
        assert [d[0] for d in await send(*told)] == [kind for kind, _ in told]
        # A key that comes without it being finished (Enter would not send the form).
        assert await send(("compose", "하"), ("key", "Enter")) == [
            ("compose", "하"),
            ("text", "하"),
            ("key", "Enter"),
        ]
        # Handed back in the middle: finished before the agent's step, once.
        await send(("compose", "하"))
        browser.control(False)
        assert await send(("text", "한")) == []
        for _ in range(2):
            await browser.use("r", "enter", lambda d: d.enter("e1"))
        assert driver.done == [("text", "하"), ("enter", "e1"), ("enter", "e1")]
        # Handed back and taken again: what comes now does not replace it.
        browser.control(True)
        await send(("compose", "하"))
        browser.control(False)
        browser.control(True)
        assert await send(("compose", "ㄱ")) == [("text", "하"), ("compose", "ㄱ")]
        # Another page by itself: there is nothing to finish on it.
        browser._on_load(True)  # pyright: ignore[reportPrivateUsage]
        assert await send(("key", "Tab")) == [("key", "Tab")]
        await browser.close()

    asyncio.run(go())


def test_there_are_pictures_only_while_somebody_looks(tmp_path: Path) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        panel, laptop = browser.watch(), browser.watch()

        async def frames(screen: Any) -> list[int]:
            await asyncio.sleep(0)
            found = [screen.get_nowait() for _ in range(screen.qsize())]
            return [m["size"] for m in found if m["type"] == "frame"]

        # The agent works the same with nobody there.
        await browser.use("r", "open", lambda d: d.goto("https://a.example"), opens=True)
        await browser.use("r", "click", lambda d: d.click("e1"))
        browser.resize(900)
        assert await frames(panel) == [] and driver.shown == []

        browser.look(panel, True, True)
        [first] = await frames(panel)
        browser.look(laptop, True, True)  # another one: it goes on as it was
        browser.look(laptop, True, True)
        browser.look(panel, False, False)
        assert await frames(panel) == [] and driver.shown == [True]
        browser.unwatch(laptop)  # gone without a word
        await asyncio.sleep(0)
        assert driver.shown == [True, False]
        driver.on_frame("b2xk", 900)  # one that was on its way
        assert await frames(panel) == []
        assert [m["type"] for m in [browser.watch().get_nowait()]] == ["state"]

        # Somebody again: a picture at once, and a press on the one from before does nothing.
        browser.control(True)
        browser.look(panel, True, True)
        await browser.input({"type": "click", "x": 1, "y": 1, "size": first})
        await browser.input({"type": "text", "text": "x"})
        assert driver.done == [("click", "e1")]
        [now] = await frames(panel)
        await browser.input({"type": "click", "x": 1, "y": 1, "size": now})
        assert driver.done[1:] == [("mouse", (1.0, 1.0))]

        # A browser opened while somebody looks shows itself.
        await browser.close()
        driver.shown.clear()
        await browser.use("r", "open", lambda d: d.goto("https://a.example"), opens=True)
        assert driver.shown == [True] and len(await frames(panel)) == 1

    asyncio.run(go())


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """`idle_loop` with its time in hand: `await later(minutes)`."""
    asleep: list[asyncio.Future[None]] = []
    now = 1000.0
    real = asyncio.sleep

    async def sleep(seconds: float) -> None:
        if seconds != 30:
            return await real(seconds)
        asleep.append(asyncio.get_running_loop().create_future())
        await asleep[-1]

    async def later(minutes: float) -> None:
        nonlocal now
        for _ in range(int(minutes * 2)):
            now += 30.001
            asleep.pop().set_result(None)
            while not asleep:
                await real(0)

    class Loop:
        def time(self) -> float:
            return now

    monkeypatch.setattr("argos.agent_browser.asyncio", _With(asyncio, sleep, Loop))
    yield later


class _With:
    """asyncio, but `idle_loop` sleeps and reads the time of the test."""

    def __init__(self, real: Any, sleep: Any, loop: Any) -> None:
        self._real, self.sleep, self.get_running_loop = real, sleep, loop

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def test_a_page_closes_when_nobody_uses_it_any_more(tmp_path: Path, clock: Any) -> None:
    async def go() -> None:
        driver = FakeDriver()
        browser = make(tmp_path, driver)
        timer = asyncio.create_task(browser.idle_loop())
        await asyncio.sleep(0)
        ended = asyncio.Event()

        def size() -> int:
            return browser._size  # pyright: ignore[reportPrivateUsage]

        def is_open() -> bool:
            return browser.state()["open"]

        async def opened(run: str = "r") -> None:
            await browser.use(run, "open", lambda d: d.goto("https://a.example"), opens=True)

        async def closes_after(minutes: float) -> None:
            await clock(minutes)
            assert is_open()
            await clock(1)
            assert not is_open()

        # Only the agent used it. While its run goes on (it waits for an approval, say) the
        # page stays, also when another run used it since; then the time counts from its end.
        browser.supervisor.start("run", ended.wait(), kind="agent", ref="r")
        await opened()
        await opened("r2")
        await clock(40)
        assert is_open()
        ended.set()
        await asyncio.sleep(0.01)
        await closes_after(3)
        # What the model is told when it goes on with that page in a later turn.
        with pytest.raises(BrowserError, match="closed after a few minutes.*browser_open"):
            await browser.use("r3", "read", lambda d: d.snapshot())

        # The user has it: as long as they like, and then longer than the agent's.
        await opened()
        browser.control(True)
        await browser.input({"type": "click", "x": 1, "y": 1, "size": 0})  # on no picture
        await clock(40)
        browser.control(False)
        await closes_after(3)
        await opened()
        browser.control(True)
        await browser.input({"type": "scroll", "dy": 1, "size": 0})
        assert driver.done[-1][0] != "scroll"
        browser.look(watched := browser.watch(), True, False)
        await asyncio.sleep(0.01)
        await browser.input({"type": "scroll", "dy": 1, "size": size()})
        await clock(40)
        browser.control(False)
        await closes_after(15)
        browser.unwatch(watched)

        # Opened by hand and handed back at once.
        browser.control(True)
        await browser.input({"type": "goto", "url": "b.example"})
        browser.control(False)
        await closes_after(15)

        # Closed, it is a new one: the agent's again. An open panel keeps it, seen or not.
        await opened()
        await closes_after(3)
        await opened()
        screen = browser.watch()
        browser.look(screen, False, True)
        await closes_after(15)
        await opened()
        await clock(10)
        browser.look(screen, True, False)  # the small laptop is no reason to keep it
        await closes_after(3)
        timer.cancel()

    asyncio.run(go())
