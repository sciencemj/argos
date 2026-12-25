// The film, scene by scene: one day, one window that comes apart into its layers. Every scene
// starts at the time it is given and returns when the next one starts. Places are in the app's
// own pixels, from the window's top left corner; `k` is how large one of them is in the frame.
import * as f from "./engine.js";

const { tl, cam, lift, turn, show, enter, find, next, spot, appear, move, leave, press, hide, type, stream } = f;
const $ = (query) => document.querySelector(query);

const BUBBLE = "ol.content-in > li:last-child > p";
const ANSWERING = ["chat.loading", "chat.reading", "chat.tool-prep", "chat.tool-event", "chat.tool-task", "chat.writing", "chat.answered"];
/** How far behind Today the window of the chat stands. */
const BEHIND = -2400;
/** The windows, the states each one shows, and what can rise off its page. */
const PLAN = {
  today: {
    states: ["today.morning", "today.checked"],
    parts: {
      side: { q: "nav", round: true },
      row: { q: "nav a[href^='/s/']" },
      words: { q: "h1", card: false },
      day: { q: "section ol", card: false },
      list: { q: "section ul", card: false },
      box: { q: ".desk" },
    },
  },
  chat: {
    z: BEHIND,
    states: ["chat.empty", "chat.typed", ...ANSWERING],
    parts: {
      side: { q: "nav", round: true, in: ["chat.empty", "chat.typed"] },
      box: { q: ".desk", in: ["chat.empty", "chat.typed", "chat.loading", "chat.reading", "chat.tool-prep"] },
      bubble: { q: "ol.content-in > li > p", in: ANSWERING },
      answer: { q: "ol.content-in > li:last-child > div", in: ANSWERING, plate: true },
    },
  },
  tabs: { states: ["chat.events", "chat.tasks"], parts: { row: { q: "main ul > li", i: 1, plate: true } } },
  errand: {
    states: ["browser.reading", "browser.tool-open", "browser.laptop"],
    parts: { bubble: { q: BUBBLE }, laptop: { q: ".laptop", in: ["browser.laptop"], card: false }, box: { q: ".desk" } },
  },
  library: {
    states: ["browser.front", "browser.front-press", "browser.rooms", "browser.rooms-press", "browser.friday", "browser.friday-press"],
    parts: { panel: { q: "aside" }, pointer: { q: ".browser-pointer", card: false, in: ["browser.front-press", "browser.rooms", "browser.rooms-press", "browser.friday", "browser.friday-press"] } },
  },
};
/** The app's own line of the day, on the page of Today. */
const LINE = { x: 332, y: 184.8, width: 760 };

function intro() {
  f.ribbon(LINE.width, { x: LINE.x, y: LINE.y, z: 1 });
  f.board("t-intro", { x: LINE.x, y: -206, size: 71 });
  cam("today", { x: 520, y: 60, k: 2.3, ry: -42, rx: 9 }, 0, 0);
  cam("today", { x: 712, y: 4, k: 2, ry: -6, rx: 2 }, 0, 2.9, "power2.out");
  tl.fromTo(".track", { scaleX: 0.16 }, { scaleX: 1, duration: 1.15, ease: "power1.inOut", immediateRender: true }, 0);
  // What the line passes comes up behind it.
  const passed = (hour) => ((hour - 8) / 16) * 0.95;
  const [hours, bars] = [".hour span", ".bar"].map((query) => document.querySelectorAll(query));
  for (const [i, hour] of [8, 12, 16, 20, 24].entries()) tl.fromTo(hours[i], { opacity: 0, y: 6 }, { opacity: 1, y: 0, duration: 0.5, immediateRender: true }, passed(hour));
  for (const [i, hour] of [10.5, 14, 19.5].entries()) tl.fromTo(bars[i], { scaleX: 0 }, { scaleX: 1, duration: 0.6, immediateRender: true }, passed(hour) + 0.05);
  for (const [id, hour] of [[".agenda-due", 13], [".graph-due", 23.5]]) tl.fromTo(id, { scale: 0 }, { scale: 1, duration: 0.45, ease: "back.out(2)", immediateRender: true }, passed(hour) + 0.05);
  tl.set(".laptop-due", { opacity: 0, immediateRender: true }, 0);
  f.raise("t-intro", 0, 1);
  tl.fromTo(".now", { opacity: 0, scaleY: 0 }, { opacity: 1, scaleY: 1, duration: 0.4, immediateRender: true }, 0.95);
  f.hour(9.2, 1.05, 1.1);
  return 3;
}

function today(t) {
  const [first, then] = ["today.morning", "today.checked"];
  // The window opens out of the line, and the words that stood on it lie down before it.
  const words = f.words("t-intro").pose;
  words.set({ oy: LINE.y + 206 }, t);
  words.to({ rx: -92 }, t, 1).to({ o: 0 }, t + 0.2, 0.2, "none");
  show(first, t);
  f.unfold("today", LINE, t, 1.3);
  cam("today", { x: 612, y: 262, k: 1.36, ry: -25, rx: 9 }, t, 1.45);
  // Its layers come apart as it opens, and settle one by one.
  for (const [part, z, i] of [["side", 150, 0], ["words", 95, 1], ["list", 60, 2], ["box", 170, 3]]) {
    lift("today", part, { z }, t + 0.3, 0.9, "sine.inOut");
    lift("today", part, { z: { words: 40, side: 46 }[part] ?? 0 }, t + 1.6 + i * 0.09, 0.9);
  }
  // The film's line is the app's own from here.
  const own = find(first, "section ol > li[aria-hidden]");
  tl.fromTo(own, { opacity: 0 }, { opacity: 1, duration: 0.15, ease: "none", immediateRender: true }, t + 1.28);
  tl.to(".now span", { opacity: 0, duration: 0.25, ease: "none" }, t + 1.1);
  f.words("day").pose.to({ o: 0 }, t + 1.43, 0.35, "none");
  enter(first, "section ol > li.group", t + 0.95, { y: 6 }, 0.4);
  f.board("t-today", { x: LINE.x, y: -122, z: -70, size: 46 });
  f.raise("t-today", t + 1.45);
  cam("today", { x: 664, y: 134, k: 2.02, ry: -11, rx: 6 }, t + 1.55, 1.2);
  cam("today", { x: 676, y: 130, k: 2.1, ry: -5, rx: 4 }, t + 2.6, 2.6, "sine.inOut");
  // One thing done: the sentence comes forward and says so.
  appear("today", [560, 330], t + 3.15);
  move(next(first), t + 3.25, 0.6);
  press(first, t + 4);
  show(then, t + 4.05);
  tl.fromTo(find(then, ".task-tick path")[0], { strokeDashoffset: 24 }, { strokeDashoffset: 0, duration: 0.3, ease: "power2.out", immediateRender: true }, t + 4.07);
  lift("today", "words", { z: 92 }, t + 4.03, 0.45, "back.out(1.6)");
  f.finish("agenda", t + 4.1);
  leave(t + 4.3, [70, 60]);
  return t + 5.35;
}

function chat(t) {
  // To the space the way one goes there: by its name in the side bar, and through it.
  cam("today", { x: 330, y: 313, k: 1.72, ry: 9, rx: -0.4 }, t, 0.85);
  lift("today", "words", { z: 0 }, t, 0.6);
  lift("today", "side", { z: 80 }, t, 0.7);
  move(spot("today.checked", "nav a[href^='/s/']"), t + 0.05, 0.75, "side");
  press("today.checked", t + 1);
  hide(t + 1.1);
  f.words("day").pose.set({ x: -440, y: 610, z: BEHIND - 380, s: 1.7 }, t + 1).to({ o: 1 }, t + 1.6, 0.2, "none");
  tl.set(".now span", { opacity: 1 }, t + 1);
  show("chat.empty", t + 1);
  f.dive("today", "row", "side", "chat", t + 1.06, 1.35, { x: 240, y: 318, k: 1.22, ry: 4, rx: 2 });
  f.hour(10 + 5 / 60, t + 1.45, 1);
  turn("chat", { ry: -24 }, t + 1.85, 0.95);
  f.board("t-chat", { x: -452, y: 40, z: BEHIND - 60, size: 76 });
  f.raise("t-chat", t + 1.85);
  lift("chat", "side", { z: 60 }, t + 1.85, 0.8);
  lift("chat", "box", { z: 120 }, t + 1.95, 0.9);
  // The message box, off the window's lower edge.
  const b = t + 3.5;
  cam("chat", { x: 690, y: 372, z: 40, k: 1.84, ry: 9, rx: 7 }, b, 1.15);
  f.drop("t-chat", b + 0.9);
  turn("chat", { ry: -5 }, b, 1.15);
  lift("chat", "side", { z: 0 }, b + 0.2, 0.8);
  type("chat.typed", next("chat.empty").type, b + 0.7, 2.3);
  cam("chat", { x: 704, y: 386, z: 40, k: 1.96, ry: 3, rx: 5 }, b + 1.1, 2, "sine.inOut");
  // Sent: it flies to its place in the conversation.
  const s = b + 3.25;
  show("chat.loading", s);
  lift("chat", "bubble", { z: 128, y: 296, x: -300 }, s, 0);
  lift("chat", "bubble", { x: 0, y: 0 }, s, 0.7, "power3.inOut");
  lift("chat", "bubble", { z: 40 }, s + 0.25, 0.5, "power2.inOut");
  lift("chat", "answer", { z: 84 }, s + 0.75, 0.8);
  lift("chat", "box", { z: 0 }, s + 0.1, 0.7);
  enter("chat.loading", "ol.content-in > li:last-child > div", s + 0.45);
  cam("chat", { x: 706, y: 248, k: 2.02, ry: -14, rx: 5 }, s, 1.15);
  turn("chat", { ry: 0 }, s, 1.1);
  f.note(s + 0.5, 2.4);
  show("chat.reading", s + 0.75);
  show("chat.tool-prep", s + 1);
  show("chat.tool-event", s + 1.25);
  show("chat.tool-task", s + 1.55);
  show("chat.writing", s + 1.85);
  stream("chat.writing", s + 1.85, 0.95);
  show("chat.answered", s + 2.85);
  cam("chat", { x: 694, y: 261, k: 2.12, ry: -5, rx: 3 }, s + 1.2, 2.8, "sine.inOut");
  // Both are where they belong: the tabs are the faces of a box.
  const e = s + 4.15;
  appear("chat", [640, 330], e - 0.75);
  move(next("chat.answered"), e - 0.7, 0.6);
  press("chat.answered", e);
  hide(e + 0.05);
  lift("chat", "answer", { z: 0 }, e - 0.3, 0.35, "power2.inOut");
  lift("chat", "bubble", { z: 0 }, e - 0.3, 0.35, "power2.inOut");
  f.words("day").pose.set({ x: -60, y: 760, z: BEHIND - 600, s: 1.8 }, e - 1);
  f.box("chat", "chat.events", e + 0.08, 1);
  cam("tabs", { x: 600, y: 330, k: 1.16, ry: -3, rx: 6 }, e, 0.62, "sine.inOut");
  cam("tabs", { x: 716, y: 288, k: 1.96, ry: -12, rx: 5 }, e + 0.58, 0.95);
  lift("tabs", "row", { z: 84, y: 10 }, e + 0.95, 0.55, "back.out(1.4)");
  cam("tabs", { x: 712, y: 292, k: 2.02, ry: -7, rx: 4 }, e + 1.4, 1.2, "sine.inOut");
  // The next tab is only pressed: a quiet beat between two turns. The camera walks round it.
  const d = e + 2.6;
  appear("tabs", [560, 260], d - 0.75);
  move(next("chat.events"), d - 0.7, 0.55);
  press("chat.events", d);
  lift("tabs", "row", { z: 0, y: 0 }, d - 0.35, 0.35);
  show("chat.tasks", d + 0.05);
  leave(d + 0.35, [90, 26]);
  hide(d + 0.6);
  cam("tabs", { x: 738, y: 284, k: 2.02, ry: 12, rx: 4 }, d - 0.1, 1.6);
  lift("tabs", "row", { z: 84, y: 5 }, d + 0.3, 0.55, "back.out(1.4)");
  return d + 2.1;
}

function browser(t) {
  // The window turns over, and the day goes by behind it.
  lift("tabs", "row", { z: 0, y: 0 }, t - 0.3, 0.3, "power2.inOut");
  f.flip("tabs", "browser.reading", t, 1.2);
  const day = f.words("day").pose;
  day.set({ x: -250, y: 330, z: BEHIND - 700, s: 2.2 }, t - 0.5);
  cam("errand", { x: 600, y: 318, k: 1.1, ry: 0, rx: 2 }, t - 0.05, 0.75);
  f.hour(13 + 20 / 60, t + 0.15, 1.1);
  cam("errand", { x: 940, y: 316, k: 1.2, ry: 4, rx: -6 }, t + 0.65, 1);
  day.to({ x: 800, y: 600, z: BEHIND - 420, s: 1.9 }, t + 0.6, 1.05);
  turn("errand", { ry: 21 }, t + 1.0, 0.9);
  f.board("t-browser", { x: 1196, y: 90, z: BEHIND - 40, size: 78 });
  f.raise("t-browser", t + 1.05);
  f.note(t + 1.4, 1.35);
  show("browser.tool-open", t + 1.65);
  const small = "browser.laptop";
  const [lid, image] = [".laptop-lid", ".laptop img"].map((query) => spot(small, query).at);
  const glass = new DOMRect(lid.x + 5, lid.y + 5, lid.width - 10, lid.height - 12); // inside its frame
  show(small, t + 1.95);
  f.glide(small, t + 1.95);
  enter(small, ".laptop", t + 1.95, { y: 10 }, 0.26);
  tl.fromTo(f.each(small, ".laptop-lid"), { rotationX: -88 }, { rotationX: 0, duration: 0.7, ease: "app", immediateRender: true }, t + 2.1);
  lift("errand", "laptop", { z: 90 }, t + 2.1, 0.9);
  // To the laptop, and into its screen: what it shows is really there, behind it.
  const p = t + 3.05;
  cam("errand", { x: 380, y: 400, z: 90, k: 3.1, ry: 3.5, rx: 0 }, p, 1.2);
  turn("errand", { ry: 0 }, p, 1.2);
  appear("errand", [560, 480], p + 0.35, "laptop");
  move(next(small), p + 0.45, 0.65, "laptop");
  press(small, p + 1.3);
  hide(p + 1.38);
  f.through("errand", "laptop", { glass, image }, "library", { state: "browser.front", picture: "aside img" }, p + 1.42, 1.25, { x: 888, y: 322, k: 1.66, ry: -2, rx: 1 });
  const l = p + 2.7;
  lift("library", "panel", { z: 60 }, l - 0.45, 0.9);
  // The agent's steps: it points, presses, and the next page is there.
  cam("library", { x: 800, y: 318, k: 2.3, ry: -7, rx: 4 }, l - 0.1, 1.2);
  cam("library", { x: 884, y: 430, k: 2.46, ry: 7, rx: 4 }, l + 1.05, 1.2);
  cam("library", { x: 884, y: 438, k: 2.6, ry: 3, rx: 3 }, l + 2.1, 2.2, "sine.inOut");
  lift("library", "pointer", { z: 84 }, l + 0.45, 0.01);
  const steps = [
    ["browser.front-press", "browser.rooms", null, 0.45],
    ["browser.rooms-press", "browser.friday", "browser.rooms", 2.1],
  ];
  for (const [push, page, before, at] of steps) {
    show(push, l + at);
    f.agent(push, before, l + at);
    show(page, l + at + 0.7);
  }
  show("browser.friday-press", l + 3.35);
  f.agent("browser.friday-press", "browser.friday", l + 3.35);
  return l + 4.35;
}

async function start() {
  await f.load(PLAN);
  await document.fonts.ready;
  let t = intro();
  for (const scene of [today, chat, browser]) t = scene(t);
  f.end(t);
  player();
  window.__argosTimeline = tl;
  window.__argosMotion = f.motion;
}

function player() {
  const [film, vp, play, scrub, time] = ["#film", "#vp", "#play", "#scrub", "#time"].map($);
  const fit = () => {
    film.style.transform = `scale(${vp.clientWidth / 1920})`;
  };
  new ResizeObserver(fit).observe(vp);
  fit();
  const clock = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const sync = () => {
    const playing = !tl.paused() && tl.progress() < 1;
    scrub.value = Math.round(tl.progress() * 1000);
    time.textContent = `${clock(tl.time())} / ${clock(tl.duration())}`;
    play.textContent = playing ? "❚❚" : "▶";
    play.setAttribute("aria-label", playing ? play.dataset.pause : play.dataset.play);
  };
  const toggle = () => {
    if (tl.progress() >= 1) tl.restart();
    else tl.paused(!tl.paused());
    sync();
  };
  const jump = (seconds) => {
    tl.time(Math.min(tl.duration(), Math.max(0, tl.time() + seconds)));
    sync();
  };
  tl.eventCallback("onUpdate", () => {
    f.draw();
    sync();
  });
  tl.eventCallback("onComplete", sync);
  play.addEventListener("click", toggle);
  $("#restart").addEventListener("click", () => {
    tl.restart();
    sync();
  });
  scrub.addEventListener("input", () => {
    tl.pause();
    tl.progress(scrub.value / 1000);
    sync();
  });
  window.addEventListener("keydown", (event) => {
    if (event.target.tagName === "BUTTON" && event.key === " ") return;
    if (event.key === " ") {
      event.preventDefault();
      toggle();
    } else if (event.target !== scrub && event.key === "ArrowRight") jump(2);
    else if (event.target !== scrub && event.key === "ArrowLeft") jump(-2);
  });
  // #p30 opens the film paused at 30 s, #t30 plays from there.
  const [, how, at] = location.hash.match(/^#([tp])(\d+(?:\.\d+)?)$/) ?? [];
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (at) tl.time(Number(at));
  f.draw();
  if (how !== "p" && !calm) tl.play();
  sync();
}

start();
