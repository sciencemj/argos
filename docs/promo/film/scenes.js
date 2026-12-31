// The film, scene by scene: one day, one window that comes apart into its layers. Every scene
// starts at the time it is given and returns when the next one starts. Places are in the app's
// own pixels, from the window's top left corner; `k` is how large one of them is in the frame.
import * as afternoon from "./afternoon.js";
import * as f from "./engine.js";
import * as evening from "./evening.js";

const { tl, cam, lift, turn, show, enter, find, next, spot, appear, move, leave, press, hide, type, stream } = f;
const $ = (query) => document.querySelector(query);

const ANSWERING = ["chat.loading", "chat.reading", "chat.tool-prep", "chat.tool-event", "chat.tool-task", "chat.writing", "chat.answered"];
/** How far behind Today the window of the chat stands. */
const BEHIND = -2400;
/** How far over the line of the day the words of the intro begin. */
const OVER = 390.8;
/** The windows, the states each one shows, and what can rise off its page. */
const PLAN = {
  today: {
    states: ["today.morning", "today.checked"],
    parts: {
      side: { q: "nav", round: true },
      row: { q: "nav a[href^='/s/']", in: ["today.checked"] },
      words: { q: "h1", card: false },
      list: { q: "section ul", card: false, in: ["today.morning"] },
      box: { q: ".desk", in: ["today.morning"] },
    },
  },
  chat: {
    z: BEHIND,
    states: ["chat.empty", "chat.typed", ...ANSWERING],
    parts: {
      side: { q: "nav", round: true, in: ["chat.empty", "chat.typed"] },
      box: { q: ".desk", in: ["chat.empty", "chat.typed", "chat.loading"] },
      bubble: { q: "ol.content-in > li > p", in: ANSWERING },
      answer: { q: "ol.content-in > li:last-child > div", in: ANSWERING.slice(1), plate: 14 },
    },
  },
  tabs: { states: ["chat.events", "chat.tasks"], parts: { row: { q: "main ul > li", i: 1, plate: true } } },
  errand: {
    states: ["browser.reading", "browser.tool-open", "browser.laptop"],
    parts: {
      laptop: { q: ".laptop", in: ["browser.laptop"], card: false },
      bubble: { q: "ol.content-in > li > p", in: ["browser.reading", "browser.tool-open"] },
    },
  },
};
/** The app's own line of the day, on the page of Today: lower where its sentence takes two lines. */
const line = () => {
  const { x, y, width, height } = spot("today.morning", "section ol > li[aria-hidden] > *").at;
  return { x, y: y + height / 2, width };
};

function intro() {
  const { x, y, width } = line();
  f.ribbon(width, { x, y, z: 1 });
  // The words stand there from the first frame on: it is the picture the film is shown by.
  f.board("t-intro", { x, y: y - OVER, size: 71, o: 1 });
  cam("today", { x: 692, y: y - 178, k: 2.08, ry: -23, rx: 7 }, 0, 0);
  cam("today", { x: 712, y: y - 180.8, k: 2, ry: -6, rx: 2 }, 0, 3, "sine.out");
  // The day fills up from its morning on.
  const passed = (hour) => ((hour - 8) / 16) * 0.95;
  const bars = document.querySelectorAll(".bar");
  for (const [i, hour] of [10.5, 14, 19.5].entries()) tl.fromTo(bars[i], { scaleX: 0 }, { scaleX: 1, duration: 0.6, immediateRender: true }, passed(hour) + 0.05);
  for (const [id, hour] of [[".agenda-due", 13], [".graph-due", 23.5]]) tl.fromTo(id, { scale: 0 }, { scale: 1, duration: 0.45, ease: "back.out(2)", immediateRender: true }, passed(hour) + 0.05);
  tl.set(".laptop-due", { opacity: 0, immediateRender: true }, 0);
  tl.fromTo(".now", { opacity: 0, scaleY: 0 }, { opacity: 1, scaleY: 1, duration: 0.4, immediateRender: true }, 0.95);
  f.hour(9.2, 1.05, 1.1);
  return 3.2;
}

function today(t) {
  const [first, then] = ["today.morning", "today.checked"];
  // The window opens out of the line, and the words that stood on it lie down before it.
  const words = f.words("t-intro").pose;
  words.set({ oy: OVER }, t);
  words.to({ rx: -92 }, t, 1).to({ o: 0 }, t + 0.2, 0.2, "none");
  show(first, t);
  f.unfold("today", line(), t, 1.3);
  // The line comes to the front of what opens under it, and settles in its place on the page.
  f.words("day").pose.to({ z: 140 }, t - 0.25, 0.5, "sine.inOut").to({ z: 1 }, t + 0.55, 0.7, "sine.inOut");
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
  f.board("t-today", { x: line().x, y: -122, z: -70, size: 46 });
  f.raise("t-today", t + 1.45);
  cam("today", { x: 664, y: 134, k: 2.02, ry: -11, rx: 6 }, t + 1.55, 1.2);
  cam("today", { x: 676, y: 130, k: 2.1, ry: -5, rx: 4 }, t + 2.6, 2.6, "sine.inOut");
  // One thing done: the sentence comes forward and says so.
  appear("today", [560, 330], t + 2.9);
  move(next(first), t + 3, 0.6);
  press(first, t + 3.7);
  show(then, t + 3.75);
  tl.fromTo(find(then, ".task-tick path")[0], { strokeDashoffset: 24 }, { strokeDashoffset: 0, duration: 0.3, ease: "power2.out", immediateRender: true }, t + 3.77);
  f.finish("agenda", t + 3.8);
  leave(t + 3.95, [70, 60]);
  lift("today", "words", { z: 84 }, t + 3.85, 0.5, "back.out(1.5)");
  cam("today", { x: 694, y: 112, k: 2.14, ry: -3, rx: 3 }, t + 3.85, 0.9);
  return t + 5.1;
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
  turn("chat", { ry: -24 }, t + 1.75, 0.95);
  f.board("t-chat", { x: -452, y: 40, z: BEHIND - 60, size: 76 });
  f.raise("t-chat", t + 1.6);
  lift("chat", "side", { z: 60 }, t + 1.85, 0.8);
  lift("chat", "box", { z: 120 }, t + 1.95, 0.9);
  // The message box, off the window's lower edge.
  const b = t + 4.4;
  cam("chat", { x: 690, y: 372, z: 40, k: 1.84, ry: 9, rx: 7 }, b, 1.15);
  f.drop("t-chat", b + 0.9);
  turn("chat", { ry: -5 }, b, 1.15);
  lift("chat", "side", { z: 0 }, b + 0.2, 0.8);
  type("chat.typed", next("chat.empty").type, b + 0.45, 1.75);
  cam("chat", { x: 704, y: 386, z: 40, k: 1.96, ry: 3, rx: 5 }, b + 1.05, 1.5, "sine.inOut");
  // Sent: it flies to its place in the conversation.
  const s = b + 2.35;
  f.send("chat", "chat.typed", "chat.loading", s);
  lift("chat", "answer", { z: 84 }, s + 0.6, 0.8);
  enter("chat.loading", "ol.content-in > li:last-child > div", s + 0.45);
  cam("chat", { x: 706, y: 248, k: 2.02, ry: -14, rx: 5 }, s, 1.15);
  turn("chat", { ry: 0 }, s, 1.1);
  f.note(s + 0.8, 1.9);
  show("chat.reading", s + 0.6);
  show("chat.tool-prep", s + 0.8);
  show("chat.tool-event", s + 1);
  show("chat.tool-task", s + 1.25);
  show("chat.writing", s + 1.5);
  stream("chat.writing", s + 1.5, 0.9);
  show("chat.answered", s + 2.45);
  cam("chat", { x: 694, y: 261, k: 2.12, ry: -5, rx: 3 }, s + 1.2, 2.4, "sine.inOut");
  // Both are where they belong: the tabs are the faces of a box.
  const e = s + 3.7;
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
  const d = e + 2.2;
  appear("tabs", [560, 260], d - 0.75);
  move(next("chat.events"), d - 0.7, 0.55);
  press("chat.events", d);
  lift("tabs", "row", { z: 0, y: 0 }, d - 0.35, 0.35);
  show("chat.tasks", d + 0.05);
  leave(d + 0.35, [90, 26]);
  hide(d + 0.6);
  cam("tabs", { x: 738, y: 284, k: 2.02, ry: 12, rx: 4 }, d - 0.1, 1.6);
  lift("tabs", "row", { z: 84, y: 5 }, d + 0.3, 0.55, "back.out(1.4)");
  return d + 1.45;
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
  f.raise("t-browser", t + 1);
  // What was asked comes up to the eye, and goes back before the laptop opens.
  lift("errand", "bubble", { z: 170, s: 1.6, x: -56, y: 34 }, t + 0.95, 0.75);
  lift("errand", "bubble", { z: 0, s: 1, x: 0, y: 0 }, t + 2.5, 0.4, "power2.inOut");
  f.note(t + 2.1, 1.35);
  show("browser.tool-open", t + 2.35);
  const small = "browser.laptop";
  const [lid, image] = [".laptop-lid", ".laptop img"].map((query) => spot(small, query).at);
  const glass = new DOMRect(lid.x + 5, lid.y + 5, lid.width - 10, lid.height - 12); // inside its frame
  show(small, t + 2.9);
  f.glide(small, t + 2.9);
  enter(small, ".laptop", t + 2.9, { y: 10 }, 0.26);
  tl.fromTo(f.each(small, ".laptop-lid"), { rotationX: -88 }, { rotationX: 0, duration: 0.7, ease: "app", immediateRender: true }, t + 3);
  lift("errand", "laptop", { z: 90 }, t + 3, 0.8);
  // To the laptop, and into its screen: what it shows is really there, behind it.
  const p = t + 3.6;
  cam("errand", { x: 344, y: 400, z: 90, k: 3.1, ry: 3.5, rx: 0 }, p, 1.2);
  turn("errand", { ry: 0 }, p, 1.2);
  appear("errand", [560, 480], p + 0.35, "laptop");
  move(next(small), p + 0.45, 0.65, "laptop");
  press(small, p + 1.3);
  hide(p + 1.38);
  f.through("errand", "laptop", { glass, image }, "library", { state: "browser.front", picture: "aside img" }, p + 1.42, 1.25, 1.66);
  const l = p + 2.7;
  lift("library", "panel", { z: 60 }, l - 0.45, 0.9);
  // The agent's steps: it points, presses, and the next page is there.
  cam("library", { x: 800, y: 318, k: 2.3, ry: -7, rx: 4 }, l - 0.1, 1.2);
  cam("library", { x: 884, y: 430, k: 2.46, ry: 7, rx: 4 }, l + 1.05, 1.2);
  cam("library", { x: 884, y: 438, k: 2.6, ry: 3, rx: 3 }, l + 2.1, 2.2, "sine.inOut");
  lift("library", "pointer", { z: 84 }, l + 0.45, 0.01);
  const steps = [
    ["browser.front-press", "browser.rooms", null, 0.35],
    ["browser.rooms-press", "browser.friday", "browser.rooms", 1.8],
  ];
  for (const [push, page, before, at] of steps) {
    show(push, l + at);
    f.agent(push, before, l + at);
    show(page, l + at + 0.7);
  }
  show("browser.friday-press", l + 2.95);
  f.agent("browser.friday-press", "browser.friday", l + 2.95);
  return l + 3.75;
}

async function start() {
  await f.load({ ...PLAN, ...afternoon.PLAN, ...evening.PLAN });
  await document.fonts.ready;
  let t = 0;
  for (const scene of [intro, today, chat, browser, ...afternoon.SCENES, ...evening.SCENES]) {
    f.cue("scene", t);
    t = scene(t);
  }
  f.end(t);
  player();
  window.__argosTimeline = tl;
  window.__argosMotion = f.motion;
  window.__argosCues = f.cues;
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
