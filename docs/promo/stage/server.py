"""The stage of the intro film: the real Argos server (`create_app`) with one invented day in
it and a scripted model. Everything it needs is in its own data folder; keys stay in memory,
no model is loaded, and nothing is asked of the network or of the user's own Argos, Ollama or
agents.

    uv run --project backend python docs/promo/stage/server.py ko 8011 <an empty folder>

shoot.mjs starts it. It holds the app still for the pictures: `POST /__stage/clock` sets the
time of day, and at each step of a run (reading, a tool, writing) the model waits until
`POST /__stage/go`."""

import asyncio
import json
import logging
import os
import re
import struct
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

LANG, PORT, DATA = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]).resolve()
DATA.mkdir(parents=True, exist_ok=True)
if any(DATA.iterdir()):
    sys.exit(f"{DATA} is not empty: the stage needs a folder of its own")
HOME, VAULT = DATA / "argos", DATA / "Obsidian"
HOME.mkdir()
VAULT.mkdir()
# Before argos is imported: neither a developer's .env nor their ARGOS_* settings count here.
for name in [n for n in os.environ if n.startswith("ARGOS_")]:
    del os.environ[name]
os.environ |= {"ARGOS_DATA_DIR": str(HOME), "ARGOS_SECRET_BACKEND": "memory"}
os.chdir(DATA)
logging.getLogger("httpx2").setLevel(logging.WARNING)

import httpx2
import library
import uvicorn
from argos import budgets, harness, main, mlx_embed, mlx_models, models, runner, tools
from argos import runtime as rt
from argos.agent_browser import PlaywrightDriver
from argos.config import Settings
from argos.desktop import migrate
from argos.providers import LocalityProbe
from fastapi import Body, FastAPI
from story import IdOf, Ref, Turn, at, story

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PLAYWRIGHT = Path.home() / "Library/Caches/ms-playwright"
SMALL, BIG = "qwen3.5-4b", "qwen4-35b"


# Time ------------------------------------------------------------------------------------


class _Kind(type):
    def __instancecheck__(cls, value: object) -> bool:
        return isinstance(value, datetime)


class StageTime(datetime, metaclass=_Kind):
    """`datetime` for the modules that ask what time it is: the story's day."""

    offset = timedelta(0)

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return datetime.now(tz) + cls.offset


for module in (models, runner, tools, budgets):
    module.datetime = StageTime  # type: ignore[attr-defined]


def set_clock(iso: str) -> None:
    StageTime.offset = datetime.fromisoformat(iso) - datetime.now(UTC)


# The scripted model ----------------------------------------------------------------------


class Gates:
    """Where a run stands still until the camera has what it came for."""

    def __init__(self) -> None:
        self.at: str | None = None
        self.open = asyncio.Event()

    async def stop(self, name: str) -> None:
        self.at = name
        self.open.clear()
        await self.open.wait()

    def go(self) -> None:
        self.at = None
        self.open.set()


def _found(pattern: str, text: str, name: str) -> str:
    if (hit := re.search(pattern, text)) is None:
        raise LookupError(f"{name!r} is not in what the model read: {text[:1500]}")
    return hit[1]


def fill(value: Any, read: str) -> Any:
    if isinstance(value, Ref):
        name = re.escape(value.name)
        return _found(name + r"[^\[\n]{0,40}?\[ref=(\w+)\]", read.replace("\\n", "\n"), value.name)
    if isinstance(value, IdOf):
        items, _ = json.JSONDecoder().raw_decode(read)
        return next(item["id"] for item in items if item["title"] == value.title)
    return value


class Scripted:
    vision = True

    def __init__(self, day: dict[str, Any], gates: Gates) -> None:
        self.day, self.gates = day, gates

    async def stream(
        self, messages: list[rt.Msg], _tools: list[rt.ToolSpec]
    ) -> AsyncIterator[rt.Event]:
        last = max(i for i, m in enumerate(messages) if m.role == "user")
        asked = messages[last].content
        key = next((k for k, text in self.day["asks"].items() if text in asked), None)
        if key is None:
            print("no script for:", asked[:200], file=sys.stderr, flush=True)
            yield rt.Completion("")
            return
        number = sum(1 for m in messages[last:] if m.role == "assistant")
        turn: Turn = self.day["say"][key][number]
        for name in ("loading", "reading", "thinking"):
            if name == "reading" or name in turn.states:
                yield rt.State(name)
                await self.gates.stop(name)
        text = turn.text + ("\n\n" if turn.text and turn.calls else "")
        if text:
            for word in re.findall(r"\S+\s*", text):
                yield rt.TextDelta(word)
            await self.gates.stop("writing")
        read = messages[-1].content
        calls = [
            rt.ToolCall(f"{key}-{number}-{i}", name, {k: fill(v, read) for k, v in args.items()})
            for i, (name, args) in enumerate(turn.calls)
        ]
        for call in calls:
            yield rt.State("tool_prep", call.name)
            await self.gates.stop(f"prep:{call.name}")
        size = sum(len(m.content) for m in messages) // 3
        yield rt.Completion(text, calls, input_tokens=size, output_tokens=len(text) // 2 + 40)


# What stands in for the outside ----------------------------------------------------------


def fake_download(folder: Path, entry: Any) -> None:
    """A model folder as Argos leaves it after a download, with empty weights."""
    folder.mkdir(parents=True)
    head = json.dumps({"vision_tower.weight": {}}).encode()
    files = {
        "config.json": json.dumps({"vision_config": {}}).encode(),
        "chat_template.jinja": b"{{ enable_thinking }}",
        "model.safetensors": struct.pack("<Q", len(head)) + head,
    }
    for name, data in files.items():
        (folder / name).write_bytes(data)
    listed = [{"name": n, "size": len(d), "sha256": "0" * 64} for n, d in files.items()]
    manifest = {"repo": entry.repo, "revision": entry.revision, "files": listed}
    (folder / mlx_models.MANIFEST).write_text(json.dumps(manifest))


class WordEmbedder:
    """Texts that share words are close. Stands in for the in-app embedding model."""

    def __init__(self, entry: Any, _path: Path) -> None:
        self.model = f"mlx:{entry.repo}"

    async def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            vector = [0.01] * 256
            for word in re.findall(r"\w{2}", text.lower()):
                vector[sum(ord(c) * 31**i for i, c in enumerate(word)) % 256] += 1.0
            out.append(vector)
        return out


def outside(request: httpx2.Request) -> httpx2.Response:
    """The only address the app may ask: the invented cloud connection's model list."""
    if request.url.host == "models.example":
        return httpx2.Response(200, json={"data": [{"id": "cloud-large"}, {"id": "cloud-small"}]})
    raise httpx2.ConnectError("the stage has no network")


class NoReader:
    async def clipboard(self) -> str:
        return ""

    async def active_window(self) -> None:
        return None


def stage_connector(module: Any, found: dict[str, Any], counts: dict[str, int]) -> Any:
    """The real connector module (settings, checks) whose sync has already found these."""

    async def sync(ctx: Any) -> dict[str, int]:
        ctx.found.update(found)
        return counts

    module.sync = sync
    return module


# The server ------------------------------------------------------------------------------


def build() -> tuple[FastAPI, dict[str, Any], Gates]:
    day, gates = story(LANG), Gates()
    set_clock(at(-7, 9))
    mlx_models.ram_bytes = main_ram = lambda: 24 * 2**30  # not this Mac's
    from argos import api_agents, context_window

    api_agents.ram_bytes = context_window.ram_bytes = main_ram
    main.LocalityProbe = lambda: LocalityProbe(transport=httpx2.MockTransport(outside))  # type: ignore[assignment]
    main.MacReader = NoReader  # type: ignore[assignment,misc]
    main.memory_pressure = lambda: None  # type: ignore[assignment]

    real_tool = harness.run_tool

    async def run_tool(tool: Any, call: Any, ctx: Any) -> Any:
        await gates.stop(f"tool:{tool.name}")
        return await real_tool(tool, call, ctx)

    harness.run_tool = run_tool
    for key in (SMALL, BIG):
        fake_download(HOME / "models/mlx" / key, mlx_models.CHAT_CATALOG[key])
    embedding = "qwen3-embedding-0.6b"
    fake_download(HOME / "models/mlx-embeddings" / embedding, mlx_embed.CATALOG[embedding])
    (HOME / "browsers").symlink_to(PLAYWRIGHT)
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=HOME,
        port=PORT,
        secret_backend="memory",
        static_dir=ROOT / "frontend/dist",
        knowledge_roots=[VAULT],
    )
    migrate(settings)
    return main.create_app(settings), day, gates


def dress(app: FastAPI, day: dict[str, Any], gates: Gates) -> None:
    """After the start: the app's own swap points (the tests use the same ones)."""
    state = app.state

    async def factory(_provider: Any, _model: str) -> Scripted:
        return Scripted(day, gates)

    state.llm_factory = factory
    state.mlx_models.check = state.mlx_embeddings.check = state.mlx_voice.check = lambda: None
    state.mlx_embeddings.make = WordEmbedder
    state.notifier.mac.run = lambda _args: None
    words = day["library"]
    pointers: list[dict[str, float]] = []
    state.pointers = pointers

    class StageDriver(PlaywrightDriver):
        async def start(self, on_frame: Any, height: int, on_load: Any) -> None:
            await super().start(on_frame, height, on_load)

            async def serve(route: Any, request: Any) -> None:
                html = None
                if request.url.startswith("https://library.example/"):
                    html = library.page(words, request.url, request.post_data)
                if html is None:
                    await route.abort()
                else:
                    await route.fulfill(content_type="text/html; charset=utf-8", body=html)

            await self._page.context.route("**/*", serve)

        # The panel says what the agent is doing while it does it: a picture needs it to last.
        async def goto(self, url: str) -> int | None:
            await gates.stop("page:open")
            return await super().goto(url)

        async def click(self, ref: str) -> tuple[float, float] | None:
            # The app points a moment after a press; the film shows the pointer going there first.
            if box := await self._ref(ref).bounding_box():
                state.browser.point(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            await gates.stop("page:press")
            return await super().click(ref)

        async def fill(self, ref: str, text: str) -> None:
            await gates.stop("page:type")
            await super().fill(ref, text)

        async def where(self, selector: str) -> dict[str, float]:
            box = await self._page.locator(selector).bounding_box()
            return {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}

        async def sharp(self) -> str:
            """The page at twice the size: the app's own frames are small JPEGs."""
            clip = {"x": 0, "y": 0, "width": 1000, "height": self._height, "scale": 2}
            shot = await self._cdp.send(
                "Page.captureScreenshot", {"format": "jpeg", "quality": 88, "clip": clip}
            )
            return shot["data"]

    state.browser.make_driver = StageDriver
    point = state.browser.point

    def pointed(x: float, y: float) -> None:
        pointers.append({"x": x, "y": y})
        point(x, y)

    state.browser.point = pointed
    found = day["connectors"]
    modules = state.connectors.modules
    stage_connector(
        modules["caldav"],
        {
            "calendars": [
                {"url": f"https://calendar.example/{i}", "name": name, "writable": False}
                for i, name in enumerate(found["calendars"])
            ]
        },
        {"created": 3, "pushed": 5},
    )
    stage_connector(
        modules["canvas"],
        {
            "account": found["account"],
            "courses": [{"id": str(i), "name": name} for i, name in enumerate(found["courses"])],
        },
        {"courses": 2, "created": 2, "notices": 1},
    )
    stage_connector(modules["github"], {"account": found["account"]}, {"created": 2})


async def print_pdf(pages: list[str], title: str, path: Path) -> None:
    from playwright.async_api import async_playwright

    css = (
        "body{font:15px/1.7 'Apple SD Gothic Neo',sans-serif}section{break-after:page}"
        "td{padding:6px 14px 6px 0;vertical-align:top}"
    )
    body = "".join(f"<section>{p}</section>" for p in pages)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        await page.set_content(f"<title>{title}</title><style>{css}</style>{body}")
        await page.pdf(
            path=path, format="A4", margin=dict.fromkeys(("top", "left", "right"), "2cm")
        )
        await browser.close()


async def seed(day: dict[str, Any]) -> dict[str, Any]:
    """The day as it is before the film starts, through the app's own API."""
    async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{PORT}/api/v1", timeout=30) as http:

        async def call(method: str, path: str, **kw: Any) -> Any:
            answer = await http.request(method, path, **kw)
            if answer.status_code >= 300:
                raise RuntimeError(f"{method} {path}: {answer.status_code} {answer.text[:400]}")
            return answer.json() if answer.content else None

        # The app's own language setting: comes from another branch, 404 until then.
        answer = await http.put("/settings/language", json={"language": day["lang"]})
        if answer.status_code not in (200, 204, 404, 405):
            raise RuntimeError(f"language: {answer.status_code} {answer.text[:200]}")
        await call("PUT", "/setup", json={"done": True})
        built_in = {s["slug"]: s["id"] for s in await call("GET", "/spaces")}
        ids: dict[str, str] = {}
        for slug, name, private in day["spaces"]:
            body = {"name": name, "slug": slug, "private": private}
            if slug == "capstone":  # the built-in personal space becomes the first of these
                await call("PATCH", f"/spaces/{built_in['personal']}", json=body)
                ids[slug] = built_in["personal"]
            else:
                ids[slug] = (await call("POST", "/spaces", json=body))["id"]
        ids["today"] = built_in["today"]
        for key in (BIG, SMALL):  # the last one used is the connection's default
            await call("POST", f"/mlx/models/{key}/use")
        local = (await call("GET", "/providers"))[0]
        await call(
            "POST",
            "/providers",
            json={
                "name": day["cloud"],
                "kind": "openai",
                "base_url": "https://models.example/v1",
                "model_id": "cloud-large",
                "api_key": "stage",
            },
        )
        tier = {"provider_id": local["id"], "model_id": None}
        await call(
            "PUT",
            "/router",
            json={"adapter": "rule", "tiers": {"fast_local": tier, "balanced": tier}},
        )
        embeddings = {"source": "mlx", "mlx_model": "qwen3-embedding-0.6b"}
        await call("PUT", "/knowledge/settings", json=embeddings)
        name, title, prompt = day["bot"]
        await call(
            "POST", "/bots", json={"name": name, "display_name": title, "system_prompt": prompt}
        )
        set_clock(at(-3, 20, 5))
        for space, title, start, end in day["events"]:
            body = {"space_id": ids[space], "title": title, "starts_at": start, "ends_at": end}
            await call("POST", "/events", json=body)
        for space, title, due, status in day["tasks"]:
            body = {"space_id": ids[space], "title": title, "due_at": due, "status": status}
            await call("POST", "/tasks", json=body)
        set_clock(at(-1, 18, 40))
        pdf = DATA / "criteria.pdf"
        criteria = day["criteria"]
        await print_pdf(criteria["pages"], criteria["file"].removesuffix(".pdf"), pdf)
        files = [("capstone", criteria["file"], pdf.read_bytes())]
        files += [(s, n, body.encode()) for s, n, body in day["files"]]

        async def indexed(wanted: int) -> None:
            for _ in range(100):
                counts = (await call("GET", "/knowledge/settings"))["status"]["docs"]
                if counts.get("ready") == wanted:
                    return
                await asyncio.sleep(0.1)
            raise RuntimeError(f"documents were not indexed: {counts}")

        for i, (space, file, content) in enumerate(files, 1):
            await call(
                "POST", f"/spaces/{ids[space]}/files", params={"name": file}, content=content
            )
            await indexed(i)
        for path, body in day["vault"].items():
            (VAULT / path).parent.mkdir(parents=True, exist_ok=True)
            (VAULT / path).write_text(body)
        await call(
            "PUT", "/knowledge/obsidian", json={"path": str(VAULT), "space_id": ids["capstone"]}
        )
        await call("POST", "/knowledge/index")
        await indexed(len(files) + len(day["vault"]))
        set_clock(at(0, 21, 50))
        settings = {
            "caldav": {
                "username": day["connectors"]["apple_id"],
                "calendar_spaces": {"https://calendar.example/1": ids["algorithms"]},
            },
            "canvas": {
                "url": "https://lms.school.example",
                "course_spaces": {"0": ids["capstone"], "1": ids["algorithms"]},
            },
            "github": {"api_url": "https://git.example", "space_id": ids["capstone"]},
        }
        for key, values in settings.items():
            body = {"enabled": True, "settings": values, "secret": "stage"}
            await call("PATCH", f"/connectors/{key}", json=body)
        for _ in range(100):  # each syncs in the background: before the clock goes back
            if all(c["status"].get("last_sync_at") for c in await call("GET", "/connectors")):
                break
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("the connectors never synced")
        set_clock(at(0, 9))
    return ids


async def run(app: FastAPI, day: dict[str, Any], gates: Gates) -> None:
    info: dict[str, Any] = {}

    # POST only: the app answers every other GET with its page.
    @app.post("/__stage/info")
    async def about() -> dict[str, Any]:
        return info

    @app.post("/__stage/clock")
    async def clock(now: str = Body(embed=True)) -> None:
        set_clock(now)

    @app.post("/__stage/gate")
    async def gate() -> str | None:
        return gates.at

    @app.post("/__stage/go")
    async def go() -> None:
        gates.go()

    @app.post("/__stage/browser")
    async def browser(find: str | None = Body(default=None, embed=True)) -> dict[str, Any]:
        """The page in the agent's browser now: the frame the app shows, and a sharper one.
        With `find`: where that is on the page, in the page's own pixels."""
        agent = app.state.browser
        if find:
            return await agent._driver.where(find)
        frame = agent._frame["data"]
        return {
            "url": agent.url,
            "title": agent.title,
            "width": 1000,
            "height": agent.height,
            "frame": frame,
            "sharp": await agent._driver.sharp(),
            "pointer": app.state.pointers[-1] if app.state.pointers else None,
        }

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            raise SystemExit("the server did not start")
        await asyncio.sleep(0.05)
    dress(app, day, gates)
    ids = await seed(day)
    info |= {"lang": LANG, "spaces": ids, "asks": day["asks"], "words": day["words"]}
    print("ready", flush=True)
    await task


if __name__ == "__main__":
    asyncio.run(run(*build()))
