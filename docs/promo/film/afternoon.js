// The afternoon of the film: the booking, the files, the model. Like the scenes in scenes.js,
// each one starts at the time it is given and returns when the next one starts; there the window
// is at rest, and the next scene writes the way out of it.
import * as f from "./engine.js";

const { cam, lift, turn, show, enter, next, spot, appear, move, press, hide, type, stream } = f;

const PICKING = ["browser.front", "browser.front-press", "browser.rooms", "browser.rooms-press", "browser.friday", "browser.friday-press"];
const FILLING = ["browser.form", "browser.form-type", "browser.form-typed", "browser.mine", "browser.mine-ticked", "browser.handed-back"];
const REPLY = "ol.content-in > li:last-child > div";
const ASKED = "ol.content-in > li > p";
const FOUND = ["files.chat-reading", "files.chat-search", "files.chat-writing", "files.chat-answered"];
const THOUGHT = ["model.loading", "model.reading", "model.thinking-2", "model.thinking-9", "model.thinking-16", "model.writing", "model.answered"];
const MENU = ["model.menu", "model.point"];
const QWEN = "main li:has(> dialog[aria-label*='Qwen4'])";
const FILE = (i) => ({ q: "main ul > li", i, plate: true, in: ["files.list"] });

/** The windows of these scenes; `library` is there since the camera went into the laptop. */
export const PLAN = {
  library: {
    states: [...PICKING, ...FILLING, "browser.asking", "browser.ask", "browser.book-press", "browser.booked", "browser.tool-event", "browser.writing", "browser.answered"],
    parts: {
      panel: { q: "aside", in: [...PICKING, ...FILLING, "browser.answered"] },
      pointer: { q: ".browser-pointer", card: false, in: [...PICKING.slice(1), "browser.form"] },
      ask: { q: `${REPLY} > .bg-card`, in: ["browser.ask"] },
      answer: { q: REPLY, plate: true, in: ["browser.writing", "browser.answered"] },
    },
  },
  files: {
    states: ["files.list", ...FOUND, "files.passage"],
    parts: {
      file0: FILE(0),
      file1: FILE(1),
      file2: FILE(2),
      file3: FILE(3),
      bubble: { q: ASKED, in: FOUND },
      answer: { q: REPLY, plate: true, in: FOUND },
      passage: { q: "main ol > li", plate: true, in: ["files.passage"] },
    },
  },
  leaf: { again: true, states: ["files.list"] },
  settings: { states: ["model.settings"], parts: { row: { q: QWEN, plate: true } } },
  model: {
    states: ["model.empty", ...MENU, "model.picked", "model.typed", ...THOUGHT],
    parts: {
      box: { q: ".desk", in: ["model.empty", ...MENU, "model.picked", "model.typed", "model.loading"] },
      menu: { q: ".menu-motion", in: MENU },
      choice: { q: "[role=option]", i: 2, plate: true, in: MENU },
      bubble: { q: ASKED, in: THOUGHT },
      answer: { q: REPLY, plate: true, in: THOUGHT.slice(1) },
    },
  },
};

function booking(t) {
  const { left } = spot("browser.form", "aside").at;
  // The agent fills the form in.
  show("browser.form", t);
  lift("library", "pointer", { z: 61 }, t, 0.3);
  cam("library", { x: left + 252, y: 396, k: 2.04, ry: -6, rx: 4 }, t, 0.95);
  show("browser.form-type", t + 0.3);
  show("browser.form-typed", t + 0.6);
  // The user takes over for a moment, and hands it back.
  appear("library", [left + 330, 520], t + 0.4, "panel");
  move(next("browser.form-typed"), t + 0.45, 0.55, "panel");
  press("browser.form-typed", t + 1.15);
  show("browser.mine", t + 1.2);
  lift("library", "panel", { z: 120 }, t + 1.2, 0.5, "back.out(1.5)");
  cam("library", { x: left + 272, y: 386, k: 1.94, ry: 3, rx: 3 }, t + 1, 1.9, "sine.inOut");
  move(next("browser.mine"), t + 1.4, 0.45, "panel");
  press("browser.mine", t + 2);
  show("browser.mine-ticked", t + 2.05);
  move(next("browser.mine-ticked"), t + 2.25, 0.45, "panel");
  press("browser.mine-ticked", t + 2.85);
  show("browser.handed-back", t + 2.9);
  hide(t + 2.95);
  lift("library", "panel", { z: 0 }, t + 2.9, 0.6, "power2.inOut");
  // What it asks and the button it asks about, in one picture.
  const a = t + 3.4;
  const both = (left + 184) / 2; // half way between the card's left edge and the button's right one
  cam("library", { x: both, y: 366, k: 2.08, ry: 8, rx: 4 }, a - 0.55, 1.05);
  show("browser.asking", a);
  stream("browser.asking", a, 0.45);
  show("browser.ask", a + 0.5);
  f.glide("browser.ask", a + 0.5);
  enter("browser.ask", `${REPLY} > .bg-card`, a + 0.5);
  lift("library", "ask", { z: 150, y: 20 }, a + 0.55, 0.7, "back.out(1.4)");
  cam("library", { x: both, y: 372, k: 2.14, ry: 4, rx: 3 }, a + 0.55, 1.9, "sine.inOut");
  appear("library", [left - 170, 560], a + 1.1);
  move(next("browser.ask"), a + 1.2, 0.7, "ask");
  press("browser.ask", a + 2.2);
  hide(a + 2.3);
  lift("library", "ask", { z: 0, y: 0 }, a + 2.28, 0.22, "power2.in");
  // Allowed: it presses, and the page says so.
  const b = a + 2.5;
  show("browser.book-press", b);
  f.glide("browser.book-press", b);
  f.agent("browser.book-press", "browser.ask", b);
  cam("library", { x: 460, y: 300, k: 1.96, ry: -4, rx: 3 }, b + 0.15, 1);
  show("browser.booked", b + 0.58);
  show("browser.tool-event", b + 0.72);
  show("browser.writing", b + 0.88);
  stream("browser.writing", b + 0.88, 0.55);
  show("browser.answered", b + 1.46);
  lift("library", "answer", { z: 70 }, b + 0.88, 0.6);
  cam("library", { x: 462, y: 304, k: 1.99, ry: 0, rx: 2 }, b + 1.1, 1.5, "sine.inOut");
  return b + 2.5;
}

function files(t) {
  // The panel shuts like a door, and what the space keeps is there.
  lift("library", "answer", { z: 0 }, t - 0.3, 0.3, "power2.inOut");
  cam("library", { x: 600, y: 322, k: 1.24, ry: -5, rx: -3 }, t - 0.1, 0.8);
  f.shut("library", "panel", "files.list", "leaf", t + 0.05, 1.05);
  const day = f.words("day").pose;
  day.set(f.by("files", { x: 990, y: -66, z: -216, s: 1 }), t);
  f.hour(15 + 40 / 60, t + 1, 0.9);
  // The window lies down like a desk, and its rows rise like sheets.
  const { y } = f.by("files");
  turn("files", { rx: 40, y: y + 40 }, t + 1.05, 0.9);
  cam("files", { x: 640, y: 188, k: 1.26, ry: 7, rx: -7 }, t + 0.95, 1.05);
  f.board("t-files", f.by("files", { x: 210, y: -212, z: -216, size: 76 }));
  f.raise("t-files", t + 1.05);
  for (const [i, z] of [40, 40, 80, 40].entries()) lift("files", `file${i}`, { z }, t + 1.15 + i * 0.08, 0.75, "back.out(1.3)");
  cam("files", { x: 646, y: 192, k: 1.31, ry: 2, rx: -5 }, t + 2, 1.6, "sine.inOut");
  const a = t + 3.35;
  appear("files", [640, 300], a - 0.9);
  move(spot("files.list", "[role=tab]"), a - 0.8, 0.6);
  press("files.list", a - 0.05);
  hide(a + 0.02);
  for (const i of [0, 1, 2, 3]) lift("files", `file${i}`, { z: 0 }, a - 0.3 + i * 0.02, 0.26, "power2.inOut");
  // The question, and the answer with its source.
  show("files.chat-reading", a);
  turn("files", { rx: 0, y }, a, 0.85);
  cam("files", { x: 700, y: 260, k: 1.98, ry: -9, rx: 4 }, a, 1);
  day.to({ o: 0 }, a + 0.45, 0.2, "none");
  f.drop("t-files", a + 0.85);
  enter("files.chat-reading", REPLY, a + 0.25);
  lift("files", "bubble", { z: 44 }, a + 0.2, 0.6);
  lift("files", "answer", { z: 100 }, a + 0.25, 0.75);
  f.note(a + 0.2, 1.7);
  show("files.chat-search", a + 0.35);
  show("files.chat-writing", a + 0.65);
  stream("files.chat-writing", a + 0.65, 0.85);
  show("files.chat-answered", a + 1.52);
  cam("files", { x: 706, y: 266, k: 2.05, ry: -3, rx: 3 }, a + 1, 1.8, "sine.inOut");
  // The answer turns over: on its back is the passage it comes from.
  const c = a + 2.75;
  lift("files", "bubble", { z: 0 }, c - 0.2, 0.4, "power2.inOut");
  f.over("files", "answer", "files.passage", "passage", c, 0.8);
  const passage = spot("files.passage", "main ol > li").at;
  const middle = passage.y + passage.height / 2;
  cam("files", { x: 700, y: middle + 16, k: 2.02, ry: 4, rx: 3 }, c + 0.3, 0.9);
  cam("files", { x: 704, y: middle + 8, k: 2.1, ry: 1, rx: 2 }, c + 1.15, 1.3, "sine.inOut");
  return c + 2.1;
}

function model(t) {
  // The window falls forward, and the settings stand behind it.
  lift("files", "passage", { z: 0 }, t - 0.3, 0.35, "power2.inOut");
  cam("files", { x: 600, y: 300, k: 1.2, ry: 0, rx: -5 }, t - 0.1, 0.65);
  f.tip("files", "model.settings", { z: -900 }, t + 0.22, 0.78);
  f.words("day").pose.set(f.by("settings", { x: -940, y: 636, z: -330, s: 1.4 }), t + 0.2).to({ o: 1 }, t + 1, 0.2, "none");
  f.hour(17.5, t + 0.9, 0.8);
  turn("settings", { ry: -24 }, t + 0.35, 1);
  cam("settings", { x: 280, y: 316, k: 1.14, ry: 6, rx: 3 }, t + 0.45, 1.1);
  f.board("t-model", f.by("settings", { x: -470, y: 14, size: 84 }));
  f.raise("t-model", t + 0.88, 0.8);
  lift("settings", "row", { z: 150 }, t + 1.05, 0.75, "back.out(1.4)");
  cam("settings", { x: 276, y: 312, k: 1.17, ry: 2, rx: 2 }, t + 1.5, 1.2, "sine.inOut");
  // Its own words: 35B in about 8 GB.
  const { y, height } = spot("model.settings", QWEN).at;
  const r = t + 2.65;
  turn("settings", { ry: 0 }, r, 0.9);
  cam("settings", { x: 700, y: y + height / 2 + 6, k: 2.1, ry: 6, rx: 4 }, r, 0.95);
  cam("settings", { x: 704, y: y + height / 2 + 2, k: 2.18, ry: 1, rx: 3 }, r + 0.9, 1.2, "sine.inOut");
  f.drop("t-model", r + 1);
  // On to the window next to it, where the model is chosen.
  const m = r + 1.9;
  f.place("model", f.by("settings", { x: 1330 }));
  lift("settings", "row", { z: 0 }, m, 0.4, "power2.inOut");
  show("model.empty", m);
  cam("model", { x: 610, y: 420, k: 1.9, ry: 8, rx: 5 }, m, 0.95);
  f.remove("settings", m + 0.95);
  lift("model", "box", { z: 50 }, m + 0.3, 0.6);
  appear("model", [600, 470], m + 0.4);
  move(next("model.empty"), m + 0.45, 0.5, "box");
  press("model.empty", m + 1);
  show("model.menu", m + 1.04);
  enter("model.menu", ".menu-motion", m + 1.04, { y: 6 }, 0.16);
  for (const part of ["menu", "choice"]) lift("model", part, { z: 110 }, m + 1.04, 0.4, "back.out(1.3)");
  move(next("model.point"), m + 1.15, 0.45, "choice");
  show("model.point", m + 1.45);
  lift("model", "choice", { z: 190 }, m + 1.42, 0.45, "back.out(1.6)");
  cam("model", { x: 590, y: 400, k: 2.05, ry: 4, rx: 4 }, m + 0.95, 1.6, "sine.inOut");
  press("model.point", m + 2.1);
  hide(m + 2.12);
  show("model.picked", m + 2.18);
  // The question, and its answer.
  type("model.typed", next("model.picked").type, m + 2.22, 0.55);
  const s = m + 2.85;
  show("model.loading", s);
  lift("model", "bubble", { z: 128, y: 296, x: -300 }, s, 0);
  lift("model", "bubble", { x: 0, y: 0 }, s, 0.7, "power3.inOut");
  lift("model", "bubble", { z: 40 }, s + 0.25, 0.5, "power2.inOut");
  lift("model", "answer", { z: 84 }, s + 0.4, 0.7);
  lift("model", "box", { z: 0 }, s + 0.1, 0.6);
  enter("model.loading", REPLY, s + 0.3);
  cam("model", { x: 704, y: 262, k: 1.98, ry: -9, rx: 4 }, s, 1);
  f.note(s + 0.3, 1.5);
  show("model.reading", s + 0.35);
  show("model.thinking-2", s + 0.5);
  show("model.thinking-9", s + 0.65);
  show("model.thinking-16", s + 0.8);
  show("model.writing", s + 0.95);
  stream("model.writing", s + 0.95, 0.8);
  show("model.answered", s + 1.77);
  cam("model", { x: 706, y: 276, k: 2.05, ry: 0, rx: 1 }, s + 1, 2.1, "sine.inOut");
  for (const part of ["answer", "bubble"]) lift("model", part, { z: 0 }, s + 2.7, 0.35, "power2.inOut");
  return s + 3.05;
}

export const SCENES = [booking, files, model];
