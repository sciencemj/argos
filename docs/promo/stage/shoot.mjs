// Shoots the app for the intro film: starts the stage (server.py), uses the real app the way
// the film tells it, and keeps every state the film needs as DOM (page.mjs), next to a
// picture of the live page in that state.
// Usage: cd docs/promo/stage && bun --install=force shoot.mjs ko [scene ...]
// Writes out/<lang>.json and out/<lang>/<state>.png (not committed).
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "playwright-core";
import { PSEUDO_STATES, rewrite, STILL, serialize, styles } from "./page.mjs";

const here = import.meta.dir;
const [lang = "ko", ...only] = process.argv.slice(2);
if (!["ko", "en"].includes(lang)) throw new Error("usage: shoot.mjs ko|en [scene ...]");
const port = lang === "ko" ? 8011 : 8012;
const base = `http://127.0.0.1:${port}`;
const out = join(here, "out", lang);
mkdirSync(out, { recursive: true });

// The stage --------------------------------------------------------------------------------

const data = mkdtempSync("/tmp/argos-"); // short, and not this user's own: the settings show the notes' path
const server = spawn(
  "uv",
  ["run", "--project", join(here, "../../../backend"), "python", join(here, "server.py"), lang, String(port), join(data, "data")],
  { stdio: ["ignore", "pipe", "pipe"], detached: true }, // its own group: uv and the server stop together
);
let log = "";
await new Promise((ready, failed) => {
  const heard = (chunk) => {
    log += chunk;
    if (/^ready$/m.test(log)) ready();
  };
  server.stdout.on("data", heard);
  server.stderr.on("data", heard);
  server.on("exit", (code) => failed(new Error(`the stage stopped (${code})\n${log.slice(-3000)}`)));
});
const stage = async (what, body) => {
  const answer = await fetch(`${base}/__stage/${what}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
  if (!answer.ok) throw new Error(`${what}: ${answer.status} ${await answer.text()}`);
  return answer.json();
};
const api = async (path, method = "GET", body) => {
  const answer = await fetch(`${base}${path}`, {
    method,
    headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
    body: body && JSON.stringify(body),
  });
  if (!answer.ok) throw new Error(`${path}: ${answer.status} ${await answer.text()}`);
  return answer.json();
};
const { spaces, asks, words } = await stage("info");

const browser = await chromium.launch();
const context = await browser.newContext({
  viewport: { width: 1200, height: 640 },
  deviceScaleFactor: 2,
  locale: lang === "ko" ? "ko-KR" : "en-US",
  timezoneId: "Asia/Seoul",
});
// The desktop app's window has a drag handle for /quick; nothing else of it is used.
await context.addInitScript((css) => {
  if (location.pathname === "/quick") window.__TAURI__ = { core: { invoke: async () => {} } };
  const add = () => {
    const style = document.createElement("style");
    style.setAttribute("data-stage", "");
    style.textContent = css;
    document.documentElement.append(style);
  };
  document.documentElement ? add() : document.addEventListener("DOMContentLoaded", add);
}, STILL);
const page = await context.newPage();
const problems = [];
page.on("pageerror", (error) => problems.push(`page error: ${error.message}`));
page.on("response", (r) => {
  if (r.url().startsWith(base) && r.status() >= 400) problems.push(`${r.status()} ${r.request().method()} ${r.url()}`);
});

// Taking a state ---------------------------------------------------------------------------

const shot = { version: 1, lang, css: "", fonts: [], assets: {}, order: [], states: {}, browser: [] };
let scene = {};

/** The time of day, for the page and for the server. */
const clock = async (time, day = 15) => {
  const iso = `2027-04-${day}T${time.length === 5 ? `${time}:00` : time}+09:00`;
  await stage("clock", { now: iso });
  await page.clock.setFixedTime(new Date(iso));
  scene.time = time;
};

/** Until nothing on the page moves any more. */
const settle = async () => {
  await page.evaluate(() => document.fonts.ready.then(() => true));
  let before = "";
  for (let same = 0, tries = 0; same < 3; tries++) {
    if (tries > 80) throw new Error("the page never comes to rest");
    await page.waitForTimeout(100);
    const now = await page.evaluate(() => {
      const scrolls = [...document.querySelectorAll("*")].filter((e) => e.scrollTop).map((e) => e.scrollTop);
      return `${document.getAnimations().length} ${scrolls} ${document.documentElement.outerHTML}`;
    });
    same = now === before ? same + 1 : 0;
    before = now;
  }
};

/** One state: its DOM, and a picture of the live page. */
const take = async (name, note = "") => {
  await settle();
  const { html, assets } = await page.evaluate(serialize, PSEUDO_STATES);
  Object.assign(shot.assets, assets);
  if (!shot.css) {
    const { css, fonts } = await page.evaluate(styles);
    Object.assign(shot, { css: rewrite(css), fonts });
  }
  const { width, height } = page.viewportSize();
  const theme = await page.evaluate(() => document.documentElement.dataset.theme);
  await page.screenshot({ path: join(out, `${name}.png`), animations: "disabled", caret: "hide", omitBackground: true });
  shot.order.push(name);
  shot.states[name] = { scene: scene.name, time: scene.time, note, width, height, theme, png: `${lang}/${name}.png`, html };
  console.log(`${scene.time}  ${name}`);
};
/** What leads from the last state to the next one, for the film's pointer and keys. */
const next = async (then, target) => {
  const state = shot.states[shot.order.at(-1)];
  const box = await target?.boundingBox();
  if (box) then.at = Object.fromEntries(Object.entries(box).map(([k, v]) => [k, Math.round(v * 10) / 10]));
  state.then = [...(state.then ?? []), then];
};
const away = () => page.mouse.move(1, 1);
const press = async (target) => {
  await target.waitFor();
  await next({ press: ((await target.getAttribute("aria-label")) ?? (await target.innerText())).trim() }, target);
  await target.click();
  await away();
};
const write = async (target, text) => {
  await next({ type: text }, target);
  await target.click();
  await page.keyboard.insertText(text);
  await away();
};
const enter = async () => {
  await next({ key: "Enter" });
  await page.keyboard.press("Enter");
};

/** Lets the run go on until it stands at `gate` (null: it is done). */
const until = async (gate) => {
  for (let tries = 0; tries < 600; tries++) {
    const at = await stage("gate");
    if (at === gate && gate) return;
    if (at) await stage("go");
    else if (!gate && !(await active())) return;
    await page.waitForTimeout(25);
  }
  throw new Error(`the run never came to ${gate}: ${await stage("gate")}\n${log.slice(-2000)}`);
};
const active = async () =>
  (await api("/api/v1/runs")).some((r) => ["queued", "running", "waiting_approval"].includes(r.status));

// Finding things in either language ----------------------------------------------------------

const either = (...names) => new RegExp(`^(${names.join("|")})$`);
const button = (...names) => page.getByRole("button", { name: either(...names) }).last();
const composer = () => page.locator(".desk textarea");
const TABS = ["chat", "tasks", "events", "memories", "knowledge"];
const tab = (name) => page.getByRole("tab").nth(TABS.indexOf(name));
const approve = () => page.getByRole("button", { name: either("승인", "Approve") });
const newChat = async () => {
  const fresh = button("새 대화", "New conversation");
  if (await fresh.waitFor({ timeout: 2000 }).then(() => true, () => false)) await fresh.click(); // none yet
  await away();
};
const go = async (path, { theme = "light", width = 1200, height = 640, folded = false } = {}) => {
  await page.setViewportSize({ width, height });
  await page.goto(`${base}/favicon.svg`); // on the origin, but without the app
  await page.evaluate(
    ([look, sidebar, browser]) => {
      localStorage.clear();
      localStorage.setItem("argos.theme", look);
      localStorage.setItem("argos.sidebarCollapsed", sidebar);
      localStorage.setItem("argos.browserWidth", browser);
    },
    // In English the message box needs a little more room to keep its controls in one row.
    [theme, folded ? "1" : "0", lang === "ko" ? "680" : "565"],
  );
  await page.goto(`${base}${path}`);
  await away();
};
/** Scrolls the app's page until `target` is at its top, with some air above. */
const toTop = (target) =>
  target.evaluate((e) => {
    e.scrollIntoView({ block: "start", behavior: "instant" });
    e.closest("[data-scroller]").scrollBy({ top: -24, behavior: "instant" });
  });
const space = (slug) => `/s/${spaces[slug]}`;
/** The page the agent is on: the app's own frame, a sharper one, and where it last pressed. */
const frame = async (step) => {
  await settle();
  const { frame: small, sharp, ...at } = await stage("browser");
  const keep = (data) => {
    const name = Bun.hash(data).toString(16).padStart(16, "0").slice(-12);
    shot.assets[name] = `data:image/jpeg;base64,${data}`;
    return `asset:${name}`;
  };
  shot.browser.push({ step, ...at, frame: keep(small), sharp: keep(sharp) });
};

// The film's day -----------------------------------------------------------------------------

const scenes = {
  async today() {
    await clock("09:12");
    await go("/today");
    await page.getByText(words.first_task).first().waitFor();
    await take("today.morning", "the day as one sentence, and the ribbon");
    await press(page.getByRole("checkbox", { name: new RegExp(words.first_task) }));
    await take("today.checked", "one task ticked: the sentence says one less, the app offers to undo");
    await page.waitForTimeout(6000);
    await take("today.settled", "the notice is gone");
  },

  async chat() {
    await clock("10:05");
    await go(space("capstone"));
    await composer().waitFor();
    await take("chat.empty");
    await write(composer(), asks.plan);
    await take("chat.typed");
    await enter();
    await until("loading");
    await take("chat.loading");
    await until("reading");
    await take("chat.reading");
    await until("prep:create_event");
    await take("chat.tool-prep");
    await until("tool:create_event");
    await take("chat.tool-event");
    await until("tool:create_task");
    await take("chat.tool-task");
    await until("writing");
    await take("chat.writing", "the whole answer, still being written: the film reveals it");
    await until(null);
    await take("chat.answered");
    await press(tab("events"));
    await take("chat.events", "the presentation is in the events");
    await press(tab("tasks"));
    await take("chat.tasks", "the slides are a task, due the night before");
  },

  async browser() {
    await clock("13:20");
    await go(space("capstone"), { folded: true });
    await newChat();
    await take("browser.empty");
    await write(composer(), asks.room);
    await take("browser.typed");
    await enter();
    await until("reading");
    await take("browser.reading");
    await until("tool:browser_open");
    await take("browser.tool-open");
    await until("page:open");
    await until("reading");
    await take("browser.laptop", "the small laptop in the conversation, its screen live");
    await press(page.locator("[data-opens-browser]"));
    await page.locator("aside img").waitFor();
    await page.waitForTimeout(1200); // the page takes the panel's height
    await take("browser.front", "the panel is open: the library's front page");
    await frame("front");
    await until("page:press");
    await take("browser.front-press");
    await until("reading");
    await take("browser.rooms", "study rooms, today: nearly full");
    await frame("rooms");
    await until("page:press");
    await take("browser.rooms-press");
    await until("reading");
    await take("browser.friday", "tomorrow: room B is free at 16:00");
    await frame("friday");
    await until("page:press");
    await take("browser.friday-press");
    await until("reading");
    await take("browser.form");
    await frame("form");
    await until("page:type");
    await take("browser.form-type");
    await until("reading");
    await take("browser.form-typed");
    await frame("form-typed");
    await press(page.locator("#browser-control"));
    await take("browser.mine", "taken over: the user's own hand");
    const box = await stage("browser", { find: "input[name=projector]" });
    const screen = page.locator("aside img");
    const { x, y, width } = await screen.boundingBox();
    const at = [x + (box.x * width) / 1000, y + (box.y * width) / 1000];
    await next({ press: "page", page: box, at: { x: at[0], y: at[1], width: 0, height: 0 } });
    await page.mouse.click(...at);
    await page.waitForTimeout(800);
    await away();
    await take("browser.mine-ticked", "the user ticked the projector");
    await frame("form-ticked");
    await press(page.locator("#browser-control"));
    await take("browser.handed-back");
    await until("writing");
    await take("browser.asking", "the question, still being written");
    await stage("go");
    await until("prep:browser_click");
    await stage("go");
    await approve().waitFor();
    await take("browser.ask", "it asks before it books");
    await press(approve());
    await until("page:press");
    await take("browser.book-press");
    await until("reading");
    await take("browser.booked");
    await frame("booked");
    await until("tool:create_event");
    await take("browser.tool-event");
    await until("writing");
    await take("browser.writing");
    await until(null);
    await take("browser.answered");
    await press(page.locator("#browser-control + button"));
    await page.locator("aside img").waitFor({ state: "detached" });
    await take("browser.closed", "stopped and closed: no laptop in the scenes after this one");
  },

  async files() {
    await clock("15:40");
    // The booking is done and its conversation put away: the chat is a new one since then.
    await go(space("capstone"));
    await newChat();
    await tab("knowledge").click();
    await away();
    await page.getByText(words.criteria_file).first().waitFor();
    await take("files.list", "uploads and Obsidian notes, indexed on this Mac");
    const field = page.locator("section form input:not([type=checkbox])").first();
    await write(field, words.criteria_query);
    await take("files.typed");
    await enter();
    await page.locator("ol li").first().waitFor();
    await take("files.found");
    await toTop(page.locator("section", { has: page.locator("ol li") }).last());
    await take("files.passage", "scrolled down to it: the passage, its file and page");
    await press(tab("chat"));
    await composer().waitFor();
    await write(composer(), asks.criteria);
    await take("files.chat-typed");
    await enter();
    await until("reading");
    await take("files.chat-reading");
    await until("tool:search_knowledge");
    await take("files.chat-search");
    await until("writing");
    await take("files.chat-writing");
    await until(null);
    await take("files.chat-answered", "the answer names its file and page");
  },

  async model() {
    await clock("17:30");
    await go(space("algorithms"));
    await composer().waitFor();
    await take("model.empty");
    const menu = page.locator(".desk button[aria-haspopup=listbox]").nth(1);
    await press(menu);
    await page.getByRole("option", { name: /Qwen4/ }).waitFor();
    await take("model.menu");
    await page.getByRole("option", { name: /Qwen4/ }).hover();
    await take("model.point", "the row under the pointer");
    await press(page.getByRole("option", { name: /Qwen4/ }));
    await take("model.picked");
    await write(composer(), asks.dijkstra);
    await take("model.typed");
    await enter();
    await until("loading");
    await take("model.loading");
    await until("reading");
    await take("model.reading");
    await until("thinking");
    for (const seconds of [2, 9, 16]) {
      await clock(`17:30:${String(seconds).padStart(2, "0")}`);
      await page.waitForTimeout(1300); // its own one-second tick
      await take(`model.thinking-${seconds}`);
    }
    await until("writing");
    await take("model.writing");
    await until(null);
    await take("model.answered");
    await go("/settings?tab=models");
    const row = page.locator("li, section").getByText("Qwen4-35B-A3B", { exact: true }).first();
    await row.waitFor();
    await row.evaluate((e) => e.scrollIntoView({ block: "center", behavior: "instant" }));
    await take("model.settings", "what the app itself says of it: 35B in about 8 GB of memory");
  },

  async private() {
    await clock("19:00");
    await go(space("health"));
    await composer().waitFor();
    await take("private.light", "the private space in the light app");
    await go(space("health"), { theme: "dark" });
    await composer().waitFor();
    await take("private.dark");
    await press(page.locator(".desk button[aria-haspopup=listbox]").nth(1));
    await page.getByRole("option", { name: /Qwen4/ }).waitFor();
    await take("private.menu", "the cloud connection cannot be used here");
    await page.keyboard.press("Escape");
    await write(composer(), asks.sleep);
    await take("private.typed");
    await enter();
    await until("reading");
    await take("private.reading");
    await until("tool:search_knowledge");
    await take("private.search");
    await until("writing");
    await take("private.writing");
    await until(null);
    await take("private.answered", "answered on this device");
  },

  async control() {
    await clock("21:10");
    // An outside agent, over MCP, asks to delete: it files a request and waits.
    const task = (await api("/api/v1/tasks")).find((one) => one.title === words.outside_task);
    await api(`/mcp?agent=${words.outside_agent}`, "POST", {
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: { name: "delete_task", arguments: { id: task.id } },
    });
    await go("/approvals");
    await approve().waitFor();
    await take("control.ask", "who asks, and what would go: nothing is deleted yet");
    await press(approve());
    await approve().waitFor({ state: "detached" });
    await take("control.approved");
    await press(page.locator("nav a[href$='/activity']").first());
    await page.getByRole("tab").nth(1).click();
    await page.locator("main button[aria-haspopup=listbox]").first().click();
    await page.getByRole("option", { name: either("할 일", "Task") }).click();
    await away();
    const entry = page.locator("ol > li").first();
    await entry.filter({ hasText: words.outside_task }).waitFor();
    await take("control.ledger", "its other tab, only tasks: the deletion is on top, with its undo");
    await press(entry.getByRole("button", { name: either("되돌리기", "Undo") }));
    await take("control.undone");
    await go(`${space("capstone")}?tab=tasks`);
    await page.getByText(words.outside_task).first().waitFor();
    await take("control.tasks-back", "the task is back");
  },

  async anywhere() {
    await clock("22:00");
    // The quick window at the size lib.rs gives it: its list has no room there (70vh of 132 px),
    // so the same command bar in the main window (Cmd+K) shows what the line will make.
    await go("/quick", { width: 560, height: 132 });
    const field = page.getByRole("combobox");
    await field.waitFor();
    await take("quick.empty");
    await write(field, words.quick);
    await page.waitForTimeout(500);
    await take("quick.typed", "the desktop app's small window, in its real size");
    await go("/today");
    await composer().waitFor();
    await take("quick.today-before");
    await next({ key: "Meta+K" });
    await page.keyboard.press("Meta+K");
    await field.waitFor();
    await take("quick.bar");
    let answer;
    const typing = new Promise((done) => { answer = done; });
    await page.route("**/api/v1/command", (route) => typing.then(() => route.continue()));
    await write(field, words.quick);
    await take("quick.bar-typing", "while the keys go down: no preview yet");
    answer();
    await page.unroute("**/api/v1/command", { behavior: "wait" });
    await page.waitForTimeout(500);
    await take("quick.bar-typed", "it says what it will make before Enter");
    await enter();
    await field.waitFor({ state: "detached" });
    await page.getByText(words.quick_made).first().waitFor();
    await take("quick.made", "on today's list and on the ribbon");
    // What the connections bring: each syncs once, and this is what they left.
    const connections = {
      caldav: { username: "student@mail.example" },
      canvas: { url: "https://lms.school.example", course_spaces: { 1: spaces.capstone } },
      github: { api_url: "https://git.example", space_id: spaces.capstone },
    };
    for (const [key, settings] of Object.entries(connections)) {
      await api(`/api/v1/connectors/${key}`, "PATCH", { enabled: true, settings, secret: "stage" });
      for (let tries = 0; ; tries++) {
        const status = (await api("/api/v1/connectors")).find((one) => one.key === key).status;
        if (status.last_sync_at) break;
        if (tries > 100) throw new Error(`${key} never synced: ${JSON.stringify(status)}`);
        await page.waitForTimeout(100);
      }
    }
    await go("/activity");
    await page.locator("ul li").first().waitFor();
    await take("anywhere.synced", "the three syncs, and what each brought");
    await go(`${space("capstone")}?tab=tasks`);
    await take("anywhere.tasks");
  },
};

try {
  for (const [name, run] of Object.entries(scenes)) {
    if (only.length && !only.includes(name)) continue;
    scene = { name };
    await run();
  }
  if (problems.length) throw new Error(`the app reported:\n${problems.join("\n")}`);
  if (/no script for/.test(log)) throw new Error(log.match(/no script for.*/)[0]);
  const file = join(here, "out", only.length ? `${lang}.part.json` : `${lang}.json`);
  writeFileSync(file, JSON.stringify(shot));
  console.log(`${shot.order.length} states, ${file}`);
} catch (error) {
  await page.screenshot({ path: join(out, "_failed.png") }).catch(() => {});
  console.error(log.slice(-1500));
  throw error;
} finally {
  await browser.close();
  server.removeAllListeners("exit");
  const stopped = new Promise((done) => server.on("exit", done));
  process.kill(-server.pid, "SIGTERM");
  await stopped;
  rmSync(data, { recursive: true, force: true });
}
