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
const FILE = (i) => ({ q: "main ul > li", i, plate: true, in: ["files.list"] });

/** The windows of these scenes; `library` is there since the camera went into the laptop. */
export const PLAN = {
  library: {
    states: [...PICKING, ...FILLING, "browser.asking", "browser.ask", "browser.book-press", "browser.booked", "browser.tool-event", "browser.writing", "browser.answered"],
    parts: {
      panel: { q: "aside", in: [...PICKING, ...FILLING, "browser.answered"] },
      pointer: { q: ".browser-pointer", card: false, in: [...PICKING.slice(1), "browser.form"] },
      question: { q: `${REPLY} .select-text`, plate: true, in: ["browser.ask"] },
      ask: { q: `${REPLY} > .bg-card`, in: ["browser.ask"] },
      answer: { q: REPLY, plate: 14, in: ["browser.writing", "browser.answered"] },
    },
  },
  files: {
    states: ["files.list", "files.chat-typed", ...FOUND, "files.passage"],
    parts: {
      file0: FILE(0),
      file1: FILE(1),
      file2: FILE(2),
      file3: FILE(3),
      box: { q: ".desk", in: ["files.chat-typed", "files.chat-reading"] },
      bubble: { q: ASKED, in: FOUND },
      answer: { q: REPLY, plate: 14, in: FOUND },
      passage: { q: "main ol > li", in: ["files.passage"] },
    },
  },
  leaf: { again: true, states: ["files.list"] },
  model: {
    states: ["model.empty", ...MENU, "model.picked", "model.typed", ...THOUGHT],
    parts: {
      box: { q: ".desk", in: ["model.empty", ...MENU, "model.picked", "model.typed", "model.loading"] },
      menu: { q: ".menu-motion", in: MENU },
      choice: { q: "[role=option]", i: 2, plate: true, in: MENU },
      bubble: { q: ASKED, in: THOUGHT },
      answer: { q: REPLY, plate: 14, in: THOUGHT.slice(1) },
    },
  },
};

function booking(t) {
  const { left } = spot("browser.form", "aside").at;
  // The agent fills the form in.
  show("browser.form", t);
  lift("library", "pointer", { z: 61 }, t, 0.3);
  cam("library", { x: 986, y: 396, k: 1.86, ry: -5, rx: 4 }, t, 0.95);
  show("browser.form-type", t + 0.3);
  show("browser.form-typed", t + 0.6);
  // The user takes over for a moment, and hands it back.
  f.board("t-hand", f.by("library", { x: 1262, y: 508, z: -40, size: 60 }));
  f.raise("t-hand", t + 0.7);
  appear("library", [left + 330, 520], t + 0.7, "panel");
  move(next("browser.form-typed"), t + 0.75, 0.55, "panel");
  press("browser.form-typed", t + 1.5);
  show("browser.mine", t + 1.55);
  lift("library", "panel", { z: 120 }, t + 1.55, 0.5, "back.out(1.5)");
  cam("library", { x: 974, y: 390, k: 1.88, ry: 3, rx: 3 }, t + 1, 2, "sine.inOut");
  move(next("browser.mine"), t + 1.7, 0.4, "panel");
  press("browser.mine", t + 2.2);
  show("browser.mine-ticked", t + 2.25);
  move(next("browser.mine-ticked"), t + 2.4, 0.4, "panel");
  press("browser.mine-ticked", t + 2.9);
  show("browser.handed-back", t + 2.95);
  hide(t + 3);
  lift("library", "panel", { z: 0 }, t + 2.95, 0.6, "power2.inOut");
  // What it asks and the button it asks about, in one picture.
  const a = t + 3.45;
  const both = (left + 184) / 2; // half way between the card's left edge and the button's right one
  cam("library", { x: both, y: 366, k: 2.08, ry: 8, rx: 4 }, a - 0.55, 1.05);
  f.drop("t-hand", a + 0.4);
  show("browser.asking", a);
  stream("browser.asking", a, 0.45);
  show("browser.ask", a + 0.5);
  f.glide("browser.ask", a + 0.5);
  enter("browser.ask", `${REPLY} > .bg-card`, a + 0.5);
  lift("library", "question", { z: 70, y: 9 }, a + 0.5, 0.5);
  lift("library", "ask", { z: 150, y: 20 }, a + 0.6, 0.7, "back.out(1.4)");
  cam("library", { x: both, y: 372, k: 2.14, ry: 4, rx: 3 }, a + 0.55, 1.9, "sine.inOut");
  appear("library", [left - 170, 560], a + 1.3);
  move(next("browser.ask"), a + 1.4, 0.7, "ask");
  press("browser.ask", a + 2.4);
  hide(a + 2.5);
  for (const part of ["ask", "question"]) lift("library", part, { z: 0, y: 0 }, a + 2.45, 0.2, "power2.in");
  // Allowed: it presses, and the page says so.
  const b = a + 2.65;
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
  return b + 2.2;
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
  // One height for all, fanned out, so that each shows both of its lines.
  for (const i of [0, 1, 2, 3]) lift("files", `file${i}`, { z: 50, y: (i - 1.5) * 9 }, t + 1.15 + i * 0.08, 0.75, "back.out(1.3)");
  cam("files", { x: 646, y: 192, k: 1.31, ry: 2, rx: -5 }, t + 2, 1.6, "sine.inOut");
  const a = t + 3.25;
  appear("files", [640, 300], a - 0.9);
  move(spot("files.list", "[role=tab]"), a - 0.8, 0.6);
  press("files.list", a - 0.05);
  hide(a + 0.02);
  for (const i of [0, 1, 2, 3]) lift("files", `file${i}`, { z: 0, y: 0 }, a - 0.3 + i * 0.02, 0.26, "power2.inOut");
  // The question, and the answer with its source.
  const typed = "files.chat-typed";
  show(typed, a);
  turn("files", { rx: 0, y }, a, 0.85);
  cam("files", { x: 706, y: 420, k: 1.9, ry: -7, rx: 5 }, a, 0.95);
  day.to({ o: 0 }, a + 0.45, 0.2, "none");
  f.drop("t-files", a + 0.85);
  lift("files", "box", { z: 80 }, a + 0.1, 0.7);
  type(typed, next("files.passage", 1).type, a + 0.12, 1);
  const s = a + 1.3;
  f.send("files", typed, "files.chat-reading", s);
  cam("files", { x: 702, y: 262, k: 2, ry: 5, rx: 4 }, s, 1);
  enter("files.chat-reading", REPLY, s + 0.3);
  lift("files", "answer", { z: 100 }, s + 0.35, 0.75);
  f.note(s + 0.6, 1.4);
  show("files.chat-search", s + 0.4);
  show("files.chat-writing", s + 0.7);
  stream("files.chat-writing", s + 0.7, 0.8);
  show("files.chat-answered", s + 1.52);
  cam("files", { x: 706, y: 266, k: 2.06, ry: -2, rx: 3 }, s + 1, 1.8, "sine.inOut");
  // The answer is left alone in the space and turns over: on its back is the passage it comes from.
  const c = s + 2.7;
  turn("files", { page: 0 }, c - 0.2, 0.35, "none");
  lift("files", "bubble", { o: 0 }, c - 0.2, 0.3, "none");
  f.over("files", "answer", "files.passage", "passage", c, 0.8);
  const { height, y: top } = spot("files.passage", "main ol > li").at;
  cam("files", { x: 712, y: top + height / 2 + 6, k: 1.96, ry: 5, rx: 4 }, c + 0.25, 0.9);
  cam("files", { x: 706, y: top + height / 2 - 6, k: 2.24, ry: 1, rx: 2 }, c + 1.1, 1.9, "sine.inOut");
  return c + 3;
}

function model(t) {
  // The window falls forward, and the one it is asked in stands behind it.
  const [first, menu, point] = ["model.empty", ...MENU];
  turn("files", { page: 1 }, t - 0.25, 0.3, "none");
  lift("files", "passage", { z: 0 }, t - 0.25, 0.35, "power2.inOut");
  cam("files", { x: 600, y: 300, k: 1.2, ry: 0, rx: -5 }, t - 0.1, 0.65);
  f.tip("files", first, { z: -900 }, t + 0.22, 0.78);
  f.words("day").pose.set(f.by("model", { x: -880, y: 636, z: -330, s: 1.4 }), t + 0.2).to({ o: 1 }, t + 0.95, 0.2, "none");
  f.hour(17.5, t + 0.85, 0.8);
  turn("model", { ry: -24 }, t + 0.35, 1);
  cam("model", { x: 280, y: 330, k: 1.16, ry: 6, rx: 3 }, t + 0.45, 1.1);
  f.board("t-model", f.by("model", { x: -470, y: 14, size: 84 }));
  f.raise("t-model", t + 0.85, 0.8);
  lift("model", "box", { z: 60 }, t + 1.05, 0.75);
  cam("model", { x: 286, y: 334, k: 1.2, ry: 2, rx: 2 }, t + 1.5, 2.6, "sine.inOut");
  // The list of models opens while the words still stand, and the large one comes forward.
  appear("model", [700, 440], t + 2);
  move(next(first), t + 2.05, 0.65, "box");
  press(first, t + 2.8);
  show(menu, t + 2.84);
  enter(menu, ".menu-motion", t + 2.84, { y: 6 }, 0.16);
  for (const part of ["menu", "choice"]) lift("model", part, { z: 90 }, t + 2.84, 0.4, "back.out(1.3)");
  move(next(point), t + 3.1, 0.6, "choice");
  show(point, t + 3.5);
  lift("model", "choice", { z: 140, y: 5 }, t + 3.5, 0.45, "back.out(1.6)");
  const m = t + 3.75;
  turn("model", { ry: 0 }, m, 1.05);
  cam("model", { x: 660, y: 404, k: 1.9, ry: 5, rx: 4 }, m, 1.05);
  f.drop("t-model", m + 0.95);
  press(point, m + 1.35);
  hide(m + 1.4);
  const typed = "model.typed";
  show("model.picked", m + 1.42);
  // The question, and its answer.
  cam("model", { x: 712, y: 420, k: 1.94, ry: 1, rx: 4 }, m + 1.25, 1, "sine.inOut");
  type(typed, next("model.picked").type, m + 1.5, 0.85);
  const s = m + 2.45;
  f.send("model", typed, "model.loading", s);
  lift("model", "answer", { z: 84 }, s + 0.4, 0.7);
  enter("model.loading", REPLY, s + 0.3);
  cam("model", { x: 704, y: 262, k: 1.98, ry: -9, rx: 4 }, s, 1);
  f.note(s + 0.6, 1.3);
  show("model.reading", s + 0.35);
  show("model.thinking-2", s + 0.5);
  show("model.thinking-9", s + 0.65);
  show("model.thinking-16", s + 0.8);
  show("model.writing", s + 0.95);
  stream("model.writing", s + 0.95, 0.8);
  show("model.answered", s + 1.77);
  cam("model", { x: 706, y: 276, k: 2.05, ry: 0, rx: 1 }, s + 1, 2, "sine.inOut");
  for (const part of ["answer", "bubble"]) lift("model", part, { z: 0 }, s + 2.4, 0.35, "power2.inOut");
  return s + 2.75;
}

export const SCENES = [booking, files, model];
