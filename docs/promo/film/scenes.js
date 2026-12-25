// The film, scene by scene: one day, one window, one ribbon. Every scene starts at the time it
// is given and returns when the next one starts.
import * as f from "./engine.js";

const { gsap } = window;
const { LARGE, SMALL, tl, WIDE, cam, column, show, enter, find, next, appear, move, place, press, hide, type, stream, send } = f;
const $ = (query) => document.querySelector(query);

/** The camera on the model menu and the message box under it. */
const MENU = [326, 276, 2.6];
/** The camera on one half of the window: the conversation, or the agent's browser. */
const half = (x, y) => [x, y, 1664 / 600];

function intro() {
  tl.fromTo(".track", { scaleX: 0 }, { scaleX: 1, duration: 1.2, ease: "power2.inOut" }, 0.45);
  // What the line passes comes up behind it.
  const passed = (hour) => 0.6 + ((hour - 8) / 16) * 0.85;
  const [hours, bars] = [".hour span", ".bar"].map((query) => document.querySelectorAll(query));
  for (const [i, hour] of [8, 12, 16, 20, 24].entries())
    tl.fromTo(hours[i], { opacity: 0, y: 8 }, { opacity: 1, y: 0, duration: 0.5 }, passed(hour));
  for (const [i, hour] of [10.5, 14, 19.5].entries())
    tl.fromTo(bars[i], { scaleX: 0 }, { scaleX: 1, duration: 0.6 }, passed(hour) + 0.05);
  for (const [id, hour] of [[".agenda", 13], [".graph", 23.5]])
    tl.fromTo(id, { scale: 0 }, { scale: 1, duration: 0.45, ease: "back.out(2)" }, passed(hour) + 0.05);
  tl.fromTo("#intro .row span", { yPercent: 105 }, { yPercent: 0, duration: 1.1, ease: "expo.out", stagger: 0.12 }, 0.7);
  tl.fromTo(".now", { opacity: 0, scaleY: 0 }, { opacity: 1, scaleY: 1, duration: 0.4 }, 1.55);
  tl.to(f.clock, { v: 9.2, duration: 1.1, ease: "power2.inOut" }, 1.7);
  // The ribbon settles in the header; the app comes up from below.
  tl.to("#brand", { y: -40, opacity: 0, duration: 0.45, ease: "power2.in" }, 3.65);
  tl.to("#intro .row span", { yPercent: -105, duration: 0.5, ease: "power2.in", stagger: 0.05 }, 3.65);
  tl.to("#day", { ...SMALL, duration: 1.15, ease: "camera" }, 3.8);
  return 4.1;
}

/** From one hour to the next. The camera steps back and the app is somewhere else: what was
 * there goes at once and the new page rises in, as in the app (`view-in`). */
function turn(state, scene, hour, t, to = WIDE) {
  cam(to, t, 0.85);
  f.head(scene, hour, t + 0.3);
  show(state, t + 0.3);
  enter(state, ".view-in", t + 0.3, { y: 6 }, 0.3);
}
/** The conversation: the last question at the top, the message box at the bottom. */
const TALK = column(212);
/** A space's tabs and what is under them. */
const TABS = column(94);

function today(t) {
  const [first, then] = ["today.morning", "today.checked"];
  show(first, t);
  tl.fromTo("#win", { y: 900 }, { y: 0, duration: 1.25, ease: "expo.out" }, t);
  f.head("today", 0, t + 0.45);
  tl.fromTo(find(first, "section[aria-label] ol")[0], { clipPath: "inset(0% 100% 0% 0%)" }, { clipPath: "inset(0% 0% 0% 0%)", duration: 0.9, ease: "power2.out", immediateRender: true }, t + 0.4);
  cam(column(16), t + 1.6);
  appear([560, 330], t + 3.0);
  move(next(first), t + 3.1, 0.7);
  press(first, t + 4.0);
  show(then, t + 4.06, 0.14);
  tl.fromTo(find(then, ".task-tick path")[0], { strokeDashoffset: 24 }, { strokeDashoffset: 0, duration: 0.3, ease: "power2.out", immediateRender: true }, t + 4.08);
  f.finish("agenda", t + 4.12);
  move([400, 300], t + 4.6, 0.5);
  return t + 5.35;
}

function chat(t) {
  // To the space the way one goes there: by its name in the sidebar.
  cam(WIDE, t, 0.8);
  move(f.spot("today.checked", "nav a[href^='/s/']"), t + 0.05, 0.75);
  press("today.checked", t + 0.95);
  show("chat.empty", t + 1.0);
  enter("chat.empty", ".view-in", t + 1.0, { y: 6 }, 0.3);
  f.head("chat", 10 + 5 / 60, t + 1.0);
  hide(t + 1.25);
  cam(TALK, t + 1.4);
  const { type: text } = next("chat.empty");
  show("chat.typed", t + 2.1);
  type("chat.typed", text, t + 2.15, 1.7);
  send("chat.loading", t + 4);
  f.note(t + 4.15, t + 7.6);
  show("chat.reading", t + 4.4);
  show("chat.tool-prep", t + 4.7);
  show("chat.tool-event", t + 5);
  show("chat.tool-task", t + 5.4);
  show("chat.writing", t + 5.8);
  stream("chat.writing", t + 5.8, 1.1);
  show("chat.answered", t + 6.95);
  // Both are where they belong.
  appear([640, 400], t + 7.4);
  cam(TABS, t + 7.7, 0.75);
  move(next("chat.answered"), t + 7.6, 0.8);
  press("chat.answered", t + 8.35);
  show("chat.events", t + 8.4);
  f.slide("chat.events", "chat.answered", t + 8.4);
  move(next("chat.events"), t + 9.1, 0.5);
  press("chat.events", t + 9.75);
  show("chat.tasks", t + 9.8);
  f.slide("chat.tasks", "chat.events", t + 9.8);
  hide(t + 10.3);
  return t + 10.85;
}

function browser(t) {
  turn("browser.empty", "browser", 13 + 20 / 60, t, column(212, 2.1, 600));
  const { type: text } = next("browser.empty");
  show("browser.typed", t + 0.95);
  type("browser.typed", text, t + 1.0, 1.25);
  send("browser.reading", t + 2.4);
  f.note(t + 2.55, t + 16.85);
  show("browser.tool-open", t + 2.7);
  const small = "browser.laptop";
  show(small, t + 3);
  enter(small, ".laptop", t + 3, { y: 10 }, 0.26);
  tl.fromTo(find(small, ".laptop-lid"), { rotationX: -88 }, { rotationX: 0, duration: 0.62, ease: "app", immediateRender: true }, t + 3.15);
  appear([640, 440], t + 3.25);
  move(next(small), t + 3.4, 0.6);
  press(small, t + 4.2);
  // The panel opens beside the conversation, and the camera goes to it.
  show("browser.front", t + 4.25);
  tl.fromTo(find("browser.front", "aside"), { x: 600 }, { x: 0, duration: 0.35, ease: "app", immediateRender: true }, t + 4.25);
  cam(WIDE, t + 4.15, 0.65);
  hide(t + 4.55);
  cam(half(601, 214), t + 5.1, 0.85);
  // The agent's steps: it points, presses, and the next page is there.
  const steps = [
    ["browser.front-press", "browser.rooms", null, 5.65],
    ["browser.rooms-press", "browser.friday", "browser.front-press", 6.95],
    ["browser.friday-press", "browser.form", "browser.rooms-press", 8.35],
  ];
  for (const [push, page, before, at] of steps) {
    show(push, t + at);
    f.agent(push, before, t + at);
    show(page, t + at + 0.6);
  }
  show("browser.form-type", t + 9.25);
  show("browser.form-typed", t + 9.55);
  show("browser.ask", t + 10);
  cam(half(0, 214), t + 10, 0.85);
  // The user takes over for a moment.
  appear([470, 440], t + 11.75);
  cam(half(601, 322), t + 12.2, 0.8);
  move(next("browser.ask"), t + 12.2, 0.85);
  press("browser.ask", t + 13.2);
  show("browser.mine", t + 13.25);
  move(next("browser.mine"), t + 13.55, 0.55);
  press("browser.mine", t + 14.25);
  show("browser.mine-ticked", t + 14.3);
  move(next("browser.mine-ticked"), t + 14.65, 0.55);
  press("browser.mine-ticked", t + 15.35);
  show("browser.handed-back", t + 15.4);
  cam(half(0, 214), t + 15.55, 0.8);
  move(next("browser.handed-back"), t + 15.55, 0.8);
  press("browser.handed-back", t + 16.5);
  show("browser.book-press", t + 16.55);
  f.agent("browser.book-press", "browser.friday-press", t + 16.65);
  hide(t + 16.8);
  // The answer and the page that proves it, side by side.
  cam([22, 148, 1.9], t + 16.65, 0.85);
  show("browser.booked", t + 17.25);
  show("browser.tool-event", t + 17.45);
  show("browser.writing", t + 17.7);
  stream("browser.writing", t + 17.7, 0.8);
  show("browser.answered", t + 18.55);
  return t + 19.55;
}

function files(t) {
  turn("files.list", "files", 15 + 40 / 60, t, TABS);
  appear([560, 330], t + 1.2);
  move([452, 420], t + 1.3, 0.6);
  move(f.spot("files.list", "[role=tab]"), t + 1.9, 0.65);
  press("files.list", t + 2.7);
  const { type: text } = next("files.passage", 1);
  show("files.chat-typed", t + 2.75);
  f.slide("files.chat-typed", "files.list", t + 2.75);
  hide(t + 2.95);
  cam(TALK, t + 2.85, 0.75);
  type("files.chat-typed", text, t + 3.25, 0.95);
  send("files.chat-reading", t + 4.35);
  f.note(t + 4.5, t + 7.4);
  show("files.chat-search", t + 4.7);
  show("files.chat-writing", t + 5.1);
  stream("files.chat-writing", t + 5.1, 1.4);
  show("files.chat-answered", t + 6.55);
  return t + 8.15;
}

function model(t) {
  turn("model.empty", "model", 17.5, t);
  cam(TALK, t + 1.05);
  appear([700, 420], t + 1.3);
  move(next("model.empty"), t + 1.35, 0.7);
  press("model.empty", t + 2.2);
  show("model.menu", t + 2.25);
  cam(MENU, t + 2.35, 0.7);
  move(next("model.point"), t + 2.55, 0.7);
  show("model.point", t + 3.05);
  press("model.point", t + 3.6);
  const { type: text } = next("model.picked");
  show("model.picked", t + 3.65);
  hide(t + 4.05);
  cam(TALK, t + 4.05, 0.75);
  show("model.typed", t + 4.3);
  type("model.typed", text, t + 4.35, 1.1);
  send("model.loading", t + 5.6);
  f.note(t + 5.75, t + 9.75);
  show("model.reading", t + 5.9);
  show("model.thinking-2", t + 6.2);
  show("model.thinking-9", t + 6.55);
  show("model.thinking-16", t + 6.9);
  show("model.writing", t + 7.25);
  cam(column(194), t + 7.5, 1.2);
  stream("model.writing", t + 7.25, 1.7);
  show("model.answered", t + 9);
  return t + 10.05;
}

function secret(t) {
  turn("private.light", "private", 19, t);
  f.night("private", t + 0.95, 0.95);
  cam(TALK, t + 1.9);
  appear([700, 420], t + 1.8);
  move(next("private.dark"), t + 1.9, 0.7);
  press("private.dark", t + 2.65);
  show("private.menu", t + 2.7);
  cam(MENU, t + 2.8, 0.7);
  move([575, 505], t + 3, 0.6);
  hide(t + 4.4);
  const { type: text } = next("private.menu");
  show("private.typed", t + 4.5);
  cam(TALK, t + 4.5, 0.75);
  type("private.typed", text, t + 4.75, 0.9);
  send("private.reading", t + 5.8);
  f.note(t + 5.95, t + 7.8);
  show("private.search", t + 6.1);
  show("private.writing", t + 6.45);
  stream("private.writing", t + 6.45, 1.0);
  show("private.answered", t + 7.5);
  return t + 8.8;
}

function control(t) {
  f.lift("control.typed", TALK, t, 0.85);
  f.head("control", 21 + 10 / 60, t + 0.3);
  cam(column(204), t + 0.95);
  send("control.tool-list", t + 2.0);
  f.note(t + 2.15, t + 5.2);
  show("control.ask", t + 2.5);
  appear([640, 380], t + 3.0);
  move(next("control.ask"), t + 3.2, 0.7);
  press("control.ask", t + 4.2);
  show("control.tool-delete", t + 4.25);
  show("control.writing", t + 4.55);
  stream("control.writing", t + 4.55, 0.45);
  show("control.answered", t + 5.05);
  // The log has it, and takes it back.
  cam(TABS, t + 6.05, 0.8);
  show("control.ledger", t + 6.25);
  enter("control.ledger", ".view-in", t + 6.25, { y: 6 }, 0.3);
  move(next("control.ledger"), t + 6.3, 0.8);
  press("control.ledger", t + 7.65, 0.6);
  show("control.undone", t + 7.7);
  move([1010, 330], t + 8.1, 0.5);
  hide(t + 8.5);
  return t + 8.7;
}

function anywhere(t) {
  turn("quick.today-before", "quick", 22, t);
  show("quick.bar", t + 1.05);
  enter("quick.bar", ".shade-in", t + 1.05, {}, 0.17);
  enter("quick.bar", ".pop-in", t + 1.05, { y: -8, scale: 0.985 }, 0.2);
  cam(column(30, 2.3, 588), t + 1.15, 0.8);
  const { type: text } = next("quick.bar");
  show("quick.bar-typing", t + 1.8);
  type("quick.bar-typing", text, t + 1.85, 1.2, "[role=combobox]");
  // It says what the line will make once the keys rest.
  show("quick.bar-typed", t + 3.2);
  show("quick.made", t + 3.95);
  cam(column(16), t + 3.95, 0.7);
  tl.fromTo(".laptop", { scale: 0 }, { scale: 1, duration: 0.45, ease: "back.out(2)" }, t + 4.35);
  // What it works with: the settings page, one connection after another.
  const links = "anywhere.connectors";
  show(links, t + 5.35);
  enter(links, ".view-in", t + 5.35, { y: 6 }, 0.3);
  f.line("links", t + 5.35);
  tl.set("#world", place(column(872)), t + 5.35);
  cam(column(1400), t + 6.55, 0.7);
  show("anywhere.mcp", t + 8.5);
  enter("anywhere.mcp", ".view-in", t + 8.5, { y: 6 }, 0.3);
  tl.set("#world", place(column(20)), t + 8.5);
  return t + 9.85;
}

function outro(t) {
  f.clear(t);
  tl.to("#win", { y: 900, duration: 0.8, ease: "power3.in" }, t);
  tl.to("#day", { ...LARGE, duration: 1.0, ease: "camera" }, t + 0.35);
  tl.to(f.clock, { v: 24, duration: 1.0, ease: "power2.inOut" }, t + 0.4);
  // The day folds into the logo.
  tl.to(".hour span, .now span", { opacity: 0, duration: 0.25, ease: "none" }, t + 1.45);
  tl.to("#day", { left: 174, top: 242, width: 0, duration: 0.7, ease: "power3.inOut" }, t + 1.5);
  tl.to(".dot, .now", { scale: 0, duration: 0.3, ease: "power2.in" }, t + 1.85);
  tl.set("#day", { opacity: 0 }, t + 2.21);
  tl.set("#brand span", { opacity: 0 }, t);
  tl.set("#brand", { y: 0, opacity: 1 }, t + 2.05);
  tl.fromTo("#brand svg", { scale: 0, rotation: -12 }, { scale: 1, rotation: 0, duration: 0.6, ease: "back.out(1.5)" }, t + 2.05);
  tl.fromTo("#brand span", { opacity: 0, x: -14 }, { opacity: 1, x: 0, duration: 0.5 }, t + 2.25);
  tl.fromTo("#outro .row span", { yPercent: 105 }, { yPercent: 0, duration: 1.0, ease: "expo.out", stagger: 0.12 }, t + 2.2);
  tl.fromTo("#address", { opacity: 0 }, { opacity: 1, duration: 0.6, ease: "none" }, t + 2.65);
  return t + 4.45;
}

async function start() {
  await f.load();
  await document.fonts.ready;
  gsap.set([".head h2 span", ".head p span", ".big .row span"], { yPercent: 105 });
  gsap.set(".world", place(WIDE));
  gsap.set("#win", { y: 900 });
  gsap.set("#day", LARGE);
  f.ribbon();
  gsap.set(["#address", ".now", ".hour span"], { opacity: 0 });
  gsap.set(".dot", { scale: 0 });
  gsap.set([".track", ".bar"], { scaleX: 0 });
  let t = intro();
  for (const scene of [today, chat, browser, files, model, secret, control, anywhere, outro]) t = scene(t);
  f.end(t);

  player();
  window.__argosTimeline = tl;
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
  tl.eventCallback("onUpdate", sync);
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
  if (how !== "p" && !calm) tl.play();
  sync();
}

start();
