// The evening of the film: private, control, quick note, links and the outro. It starts from the
// window `model` at rest; every place is given from a window, never from the space.
import * as f from "./engine.js";

const { tl, cam, lift, turn, show, enter, each, find, next, spot, appear, move, leave, press, hide, type, stream, by, place } = f;

const ANSWERING = ["private.reading", "private.search", "private.writing", "private.answered"];
const ENTRY = "ol > li";
const [FALLING, SYNCS] = [[0, 1, 2, 3, 4], ["git", "canvas", "cloud"]];
/** The windows of these scenes, the states each one shows, and what can rise off its page. */
export const PLAN = {
  private: {
    states: ["private.dark", "private.menu", "private.typed", ...ANSWERING],
    parts: {
      box: { q: ".desk", in: ["private.dark", "private.menu", "private.typed", "private.reading"] },
      menu: { q: ".menu-motion", in: ["private.menu"] },
      local: { q: ".menu-motion [role=group]", i: 1, in: ["private.menu"], plate: true },
      bubble: { q: "ol.content-in > li > p", in: ANSWERING },
      answer: { q: "ol.content-in > li:last-child > div", in: ANSWERING, plate: 14 },
    },
  },
  control: {
    page: 0,
    states: ["control.ask", "control.ledger", "control.undone"],
    parts: {
      card: { q: "main ul > li", in: ["control.ask"] },
      ...Object.fromEntries(FALLING.map((i) => [`row${i}`, { q: ENTRY, i, in: ["control.ledger"], plate: true }])),
      again: { q: ENTRY, i: 0, in: ["control.undone"], plate: true },
      undone: { q: ENTRY, i: 1, in: ["control.undone"], plate: true },
    },
  },
  bar: {
    page: 0,
    states: ["quick.bar", "quick.bar-typing", "quick.bar-typed"],
    parts: { bar: { q: "[role=dialog]" }, line: { q: "#cmd-slash", in: ["quick.bar-typed"], plate: true } },
  },
  tonight: {
    states: ["quick.today-before", "quick.made"],
    parts: { row: { q: "main section ul > li", plate: true, in: ["quick.made"] }, words: { q: "h1", card: false, in: ["quick.made"] } },
  },
  synced: { states: ["anywhere.synced"], parts: Object.fromEntries(SYNCS.map((name, i) => [name, { q: "main ul > li > div", i, plate: 5 }])) },
  tasks: {
    states: ["anywhere.tasks"],
    parts: { canvas: { q: "main ul > li", i: 2, plate: true }, git: { q: "main ul > li", i: 4, plate: true } },
  },
};

function secret(t) {
  // The window turns over. On its back is the private space, and night falls.
  const [first, menu] = ["private.dark", "private.menu"];
  const day = f.words("day").pose;
  day.set(by("model", { x: 180, y: 330, z: -700, s: 1.7, o: 0 }), t).to({ o: 1 }, t + 0.2, 0.25, "none");
  f.flip("model", first, t, 1.25, 1);
  f.remove("model", t + 1.02); // the new window starts to turn away from it
  f.night(1, t + 0.1, 1.05);
  f.hour(19, t + 0.15, 1.1);
  cam("private", { x: 600, y: 318, k: 1.1, ry: 0, rx: 2 }, t, 0.75);
  cam("private", { x: 872, y: 322, k: 1.16, ry: 3, rx: -4 }, t + 0.7, 1);
  day.to(by("private", { x: 860, y: 600, z: -380, s: 1.7 }), t + 0.55, 1.05);
  turn("private", { ry: 21 }, t + 1.05, 0.9);
  lift("private", "box", { z: 90 }, t + 1.15, 0.8);
  f.board("t-private", by("private", { x: 1164, y: 96, z: -40, size: 66 }));
  f.raise("t-private", t + 1);
  // The models it may use come forward. The cloud's stay where they are, and say why.
  const m = t + 3.65;
  appear("private", [680, 470], m - 1.1);
  move(next(first), m - 1.05, 0.65, "box");
  press(first, m - 0.25);
  show(menu, m - 0.2);
  enter(menu, ".menu-motion", m - 0.2, { y: 6 }, 0.16);
  lift("private", "box", { z: 0 }, m + 0.1, 0.7);
  cam("private", { x: 540, y: 392, k: 2.28, ry: -9, rx: 6 }, m, 1.1);
  turn("private", { ry: 0 }, m, 1.1);
  f.drop("t-private", m + 0.9);
  lift("private", "menu", { z: 46 }, m - 0.2, 0.6);
  lift("private", "local", { z: 46 }, m - 0.2, 0.3);
  lift("private", "local", { z: 84, y: 1 }, m + 0.75, 0.6, "back.out(1.3)"); // between the lines above and below it
  leave(m + 0.2, [120, 40]);
  hide(m + 0.5);
  cam("private", { x: 520, y: 408, k: 2.42, ry: 5, rx: 4 }, m + 1, 1.5, "sine.inOut");
  // The question, and its answer.
  const typed = "private.typed";
  const q = m + 2.25;
  for (const part of ["local", "menu"]) lift("private", part, { z: 0, y: 0 }, q - 0.2, 0.2, "power2.in");
  cam("private", { x: 706, y: 420, k: 1.98, ry: 1, rx: 4 }, q - 0.1, 0.9);
  type(typed, next(menu).type, q, 0.7);
  lift("private", "box", { z: 50 }, q, 0.5);
  const s = q + 0.8;
  f.send("private", typed, "private.reading", s);
  lift("private", "answer", { z: 84 }, s + 0.45, 0.7);
  enter("private.reading", "ol.content-in > li:last-child > div", s + 0.3);
  cam("private", { x: 700, y: 276, k: 2.02, ry: -9, rx: 5 }, s, 1.1);
  f.note(s + 0.6, 1.2);
  show("private.search", s + 0.5);
  show("private.writing", s + 0.8);
  stream("private.writing", s + 0.8, 0.6);
  show("private.answered", s + 1.42);
  cam("private", { x: 684, y: 290, k: 2.12, ry: -3, rx: 3 }, s + 1, 1.9, "sine.inOut");
  for (const part of ["bubble", "answer"]) lift("private", part, { z: 0 }, s + 2.2, 0.35, "power2.inOut");
  return s + 2.55;
}

function control(t) {
  // The window goes back into the dark, a card comes out of it, and it brings the light along.
  const ask = "control.ask";
  turn("private", { ...by("private", { z: -1500 }), page: 0 }, t, 0.7, "power2.in");
  f.remove("private", t + 0.7);
  place("control", by("private", { z: 1500 - 3400, rx: 16 }));
  const stand = by("private", { z: 1500 });
  show(ask, t + 0.2);
  lift("control", "card", { o: 0, z: 80 }, t, 0);
  lift("control", "card", { o: 1 }, t + 0.5, 0.3, "sine.inOut");
  turn("control", { ...stand, rx: 0 }, t + 0.2, 1.25, "glide");
  f.night(0, t + 0.5, 0.95);
  const day = f.words("day").pose;
  day.set({ o: 0 }, t - 0.5);
  cam("control", { x: 400, y: 224, k: 1.56, ry: 8, rx: 4 }, t, 1.3);
  day.set(by("control", { x: -156, y: 462, z: -260, s: 1.45 }), t + 0.8).to({ o: 1 }, t + 1, 0.3, "none");
  f.hour(21 + 10 / 60, t + 0.95, 1);
  f.board("t-control", by("control", { x: -104, y: 66, z: -50, size: 52 }));
  f.raise("t-control", t + 1); // its ink and the sky are one grey a moment before
  cam("control", { x: 412, y: 220, k: 1.74, ry: 2, rx: 2 }, t + 1.25, 2.1, "sine.inOut");
  // It asks before it deletes.
  const a = t + 4.2;
  appear("control", [600, 330], a - 1, "card");
  move(next(ask), a - 0.9, 0.65, "card");
  press(ask, a);
  hide(a + 0.15);
  lift("control", "card", { z: 0, o: 0, s: 0.97 }, a + 0.2, 0.25, "power2.in");
  f.words("t-control").pose.to({ o: 0 }, a + 0.08, 0.2, "none");
  day.to({ o: 0 }, a + 0.08, 0.2, "none");
  // Where the changes are kept: a page of its own comes up in the space the card has left.
  const [ledger, undone] = ["control.ledger", "control.undone"];
  const l = a + 0.45;
  show(ledger, l);
  turn("control", { page: 1 }, l, 0.35, "none");
  // Its rows drop into place.
  for (const [i, row] of FALLING.map((i) => `row${i}`).entries()) {
    lift("control", row, { z: 380, o: 0, rx: 24 }, l, 0);
    lift("control", row, { o: 1 }, l + 0.1 + i * 0.09, 0.15, "none");
    lift("control", row, { z: 0, rx: 0 }, l + 0.1 + i * 0.09, 0.5, "drop");
  }
  enter(ledger, `${ENTRY}:nth-child(n+6)`, l + 0.65, { y: 0 }, 0.3);
  cam("control", { x: 706, y: 200, k: 1.8, ry: -10, rx: 6 }, l - 0.2, 1.15);
  f.board("t-undo", by("control", { x: 332, y: -84, z: -20, size: 58 }));
  f.raise("t-undo", l + 0.3);
  // Undoing turns the entry over.
  const u = l + 1.85;
  lift("control", "row0", { z: 60 }, u - 0.95, 0.5);
  appear("control", [900, 330], u - 0.95);
  move(next(ledger), u - 0.85, 0.65, "row0");
  cam("control", { x: 714, y: 200, k: 1.93, ry: 5, rx: 4 }, u - 0.8, 1.1);
  press(ledger, u);
  hide(u + 0.12);
  lift("control", "row0", { rx: -90, z: 90 }, u + 0.1, 0.24, "power2.in");
  show(undone, u + 0.34);
  // The page makes room for what is there again.
  const step = find(undone, ENTRY)[0].getBoundingClientRect().height;
  tl.fromTo(each(undone, `${ENTRY}:nth-child(n+3)`), { y: -step }, { y: 0, duration: 0.45, ease: "app", immediateRender: true }, u + 0.34);
  lift("control", "undone", { rx: 90, z: 90, y: -step }, u, 0);
  lift("control", "undone", { rx: 0 }, u + 0.34, 0.4, "power2.out");
  lift("control", "undone", { y: 0, z: 60 }, u + 0.34, 0.45, "app");
  lift("control", "again", { z: 300, o: 0 }, u, 0);
  lift("control", "again", { o: 1 }, u + 0.6, 0.15, "none");
  lift("control", "again", { z: 0 }, u + 0.6, 0.45, "drop");
  cam("control", { x: 712, y: 200, k: 1.98, ry: -1, rx: 3 }, u + 0.3, 1.7, "sine.inOut");
  lift("control", "undone", { z: 0 }, u + 1.55, 0.3, "power2.inOut");
  return u + 1.85;
}

function quick(t) {
  // The page goes back and turns over: on its back is today, tonight. The command bar comes down in front of it.
  const [bar, typing, typed, before, made] = ["quick.bar", "quick.bar-typing", "quick.bar-typed", "quick.today-before", "quick.made"];
  place("bar", by("control"));
  place("tonight", by("control"));
  const [front, back] = [{ oz: -f.THICK }, { oz: -f.THICK, rx: 180 }];
  turn("control", front, t, 0);
  turn("tonight", back, t, 0);
  show(before, t);
  const far = by("control", { y: 260, z: -1300 });
  turn("control", { ...far, rx: -180 }, t, 1.05);
  turn("tonight", { ...far, rx: 0 }, t, 1.05);
  f.remove("control", t + 1.05);
  cam("bar", { x: 606, y: 96, k: 1.94, ry: 6, rx: 3 }, t, 1.05);
  show(bar, t + 0.15);
  lift("bar", "bar", { y: -620, rx: -34, z: 90 }, t, 0);
  lift("bar", "bar", { y: 0, rx: 0 }, t + 0.15, 0.8, "land");
  const day = f.words("day").pose;
  day.set({ o: 0 }, t);
  f.hour(22, t + 0.2, 0.8);
  f.drop("t-undo", t + 0.4);
  f.board("t-quick", by("bar", { x: 291, y: -112, z: 0, size: 54 }));
  f.raise("t-quick", t + 0.6);
  type(typing, next(bar).type, t + 0.85, 1.35, "[role=combobox]");
  cam("bar", { x: 604, y: 92, k: 2.04, ry: 0, rx: 3 }, t + 1.05, 1.8, "sine.inOut");
  show(typed, t + 2.25);
  lift("bar", "line", { z: 90 }, t, 0);
  lift("bar", "line", { z: 150 }, t + 2.3, 0.4, "back.out(1.6)");
  // Done with Enter: today comes back to the front, and the line lands in it as a task.
  const e = t + 2.75;
  const [from, to] = [spot(typed, "#cmd-slash").at, spot(made, "main section ul > li").at];
  lift("bar", "bar", { z: 0, s: 0.94, o: 0 }, e, 0.28, "power2.in");
  lift("bar", "line", { x: to.x + to.width / 2 - from.x - from.width / 2, y: to.y + to.height / 2 - from.y - from.height / 2, z: 190 }, e, 0.6, "power2.inOut");
  lift("bar", "line", { o: 0 }, e + 0.4, 0.1, "none");
  show(made, e + 0.3);
  turn("tonight", by("bar"), e, 0.7);
  f.words("t-quick").pose.to({ o: 0 }, e + 0.1, 0.25, "none");
  cam("bar", { x: 690, y: 190, k: 1.84, ry: -9, rx: 6 }, e, 0.9);
  lift("tonight", "row", { z: 190, o: 0 }, e, 0);
  lift("tonight", "row", { o: 1 }, e + 0.5, 0.1, "none"); // the line is gone by then
  lift("tonight", "row", { z: 44 }, e + 0.55, 0.45, "drop");
  lift("tonight", "words", { z: 76 }, e + 0.72, 0.4, "back.out(1.6)");
  for (const part of ["row", "words"]) lift("tonight", part, { z: 0 }, e + 1.6, 0.3, "power2.inOut");
  f.remove("bar", e + 0.7);
  cam("bar", { x: 694, y: 184, k: 2.08, ry: -1, rx: 3 }, e + 0.75, 1.6, "sine.inOut");
  return e + 1.9;
}

function links(t) {
  // The next page is hinged to this one, like a folding screen.
  f.hinge("tonight", "synced", t, 0.95);
  show("anywhere.synced", t);
  cam("synced", { x: 300, y: 250, k: 1.02, ry: 8, rx: 3 }, t - 0.02, 0.6, "sine.inOut");
  cam("synced", { x: 706, y: 150, k: 1.66, ry: -9, rx: 5 }, t + 0.45, 0.95);
  f.board("t-links", by("synced", { x: 332, y: -146, z: -40, size: 54 }));
  f.raise("t-links", t + 0.7);
  // Only their names stay, in front of nothing.
  for (const [i, name] of SYNCS.entries()) lift("synced", name, { z: 120, s: 1.18, y: i * 5 - 92 }, t + 0.95 + i * 0.1, 0.55, "back.out(1.3)");
  turn("synced", { page: 0 }, t + 1.1, 0.35, "none");
  f.remove("tonight", t + 1.1);
  // What they brought goes over to the space it belongs to.
  const g = t + 2.65;
  place("tasks", by("synced", { x: 1360 }));
  show("anywhere.tasks", t + 1.5);
  cam("tasks", { x: 706, y: 232, k: 1.7, ry: 7, rx: 5 }, g - 0.15, 1.1);
  f.board("t-brought", by("tasks", { x: 332, y: -72, z: -20, size: 58 }));
  f.raise("t-brought", g + 0.35);
  for (const [i, name] of ["canvas", "git"].entries()) {
    lift("synced", name, { x: 700, z: 170, s: 1, y: 0 }, g + i * 0.1, 0.5, "power2.in");
    lift("synced", name, { o: 0 }, g + 0.36 + i * 0.1, 0.14, "none");
    lift("tasks", name, { x: -620, z: 200, o: 0 }, t, 0);
    lift("tasks", name, { o: 1 }, g + 0.36 + i * 0.1, 0.14, "none");
    lift("tasks", name, { x: 0, z: 60 }, g + 0.36 + i * 0.1, 0.6, "power3.out");
  }
  f.remove("synced", g + 1.05);
  cam("tasks", { x: 710, y: 236, k: 1.76, ry: 1, rx: 3 }, g + 0.95, 1.8, "sine.inOut");
  for (const name of ["canvas", "git"]) lift("tasks", name, { z: 0 }, g + 2.05, 0.3, "power2.inOut");
  return g + 2.35;
}

function outro(t) {
  // The window closes into the line it once opened from, and the day runs out.
  const rule = spot("anywhere.tasks", "[role=tablist]").at;
  const line = { x: 332, y: rule.bottom - 0.5, width: 760 };
  const size = 70;
  const words = by("tasks", { x: line.x, y: line.y - 330, size });
  const { width, height } = f.board("t-outro", words);
  const middle = { x: line.x + width / 2, y: line.y - 330 + height / 2 };
  const day = f.words("day").pose;
  cam("tasks", { x: 712, y: line.y - 40, k: 1.9, ry: 8, rx: 5 }, t, 1.1);
  f.fold("tasks", line, t, 0.95);
  f.words("t-brought").pose.to({ o: 0 }, t, 0.2, "none");
  day.set(by("tasks", { x: line.x, y: line.y, z: 140, s: 1 }), t).to({ o: 1 }, t + 0.3, 0.25, "none");
  tl.set(".laptop-due", { opacity: 1 }, t);
  f.hour(24, t + 0.4, 0.75);
  f.finish("laptop", t + 0.76);
  f.finish("graph", t + 0.86);
  // The day goes into its line, and that to where the logo and the words come up meanwhile.
  const c = t + 1.05;
  const mark = 0.46 * 1.7 * size;
  tl.to(".hour span, .now span", { opacity: 0, duration: 0.2, ease: "none" }, c - 0.1);
  tl.to(".bar", { scaleX: 0, duration: 0.3, ease: "power2.in" }, c - 0.1);
  tl.to(".dot", { scale: 0, duration: 0.25, ease: "power2.in" }, c - 0.1);
  tl.to("#day", { width: 0, duration: 0.5, ease: "power3.inOut" }, c);
  day.to({ x: words.x + mark / 2, y: words.y + mark / 2, z: 1 }, c, 0.5, "power3.inOut");
  tl.to(".now", { scaleY: mark / 18, duration: 0.25, ease: "power2.out" }, c + 0.3);
  const [logo, name] = ["#t-outro .brand svg", "#t-outro .brand span"];
  f.cue("logo", c + 0.46);
  tl.fromTo(logo, { clipPath: "inset(0% 50% 0% 50%)" }, { clipPath: "inset(0% 0% 0% 0%)", duration: 0.55, ease: "expo.out", immediateRender: true }, c + 0.46);
  tl.fromTo(name, { opacity: 0, x: -10 }, { opacity: 1, x: 0, duration: 0.5, immediateRender: true }, c + 0.5);
  f.raise("t-outro", c + 0.2, 0.9, ".row:not(.brand)");
  day.to({ o: 0 }, c + 0.5, 0.12, "none");
  cam("tasks", { ...middle, k: 1.86, ry: -9, rx: 3 }, c - 0.15, 1.05);
  cam("tasks", { ...middle, k: 1.98, ry: -2, rx: 1 }, c + 0.8, 3, "sine.inOut");
  return c + 3.65;
}

export const SCENES = [secret, control, quick, links, outro];
