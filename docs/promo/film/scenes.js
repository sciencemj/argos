// The film, scene by scene: one day, one window, one ribbon. Every scene starts at the time it
// is given and returns when the next one starts.
import * as f from "./engine.js";

const { gsap } = window;
const { LARGE, SMALL, tl, WIDE, cam, column, cut, show, enter, find, next, glide, appear, move, leave, place, press, hide, type, stream, arrive, send } = f;
const $ = (query) => document.querySelector(query);

/** A space from its tabs down: a conversation without its message box, or a list. */
const PAGE = column(98);
/** The message box alone, in the middle of the stage. */
const BOX = column(365);
/** The model menu, its button and the message box under it. */
const MENU = [296, 184, 2];
/** An answer of a few short lines, and nothing else. */
const ANSWER = [318, 278, 3.7];

function intro() {
  tl.fromTo(".track", { scaleX: 0 }, { scaleX: 1, duration: 1.1, ease: "power2.inOut" }, 0);
  // What the line passes comes up behind it.
  const passed = (hour) => 0.15 + ((hour - 8) / 16) * 0.8;
  const [hours, bars] = [".hour span", ".bar"].map((query) => document.querySelectorAll(query));
  for (const [i, hour] of [8, 12, 16, 20, 24].entries())
    tl.fromTo(hours[i], { opacity: 0, y: 8 }, { opacity: 1, y: 0, duration: 0.5 }, passed(hour));
  for (const [i, hour] of [10.5, 14, 19.5].entries())
    tl.fromTo(bars[i], { scaleX: 0 }, { scaleX: 1, duration: 0.6 }, passed(hour) + 0.05);
  for (const [id, hour] of [[".agenda", 13], [".graph", 23.5]])
    tl.fromTo(id, { scale: 0 }, { scale: 1, duration: 0.45, ease: "back.out(2)" }, passed(hour) + 0.05);
  tl.fromTo("#intro .row span", { yPercent: 105 }, { yPercent: 0, duration: 1, ease: "expo.out", stagger: 0.1 }, 0.1);
  tl.fromTo("#about span", { yPercent: 105 }, { yPercent: 0, duration: 0.8, ease: "expo.out" }, 0.75);
  tl.fromTo(".now", { opacity: 0, scaleY: 0 }, { opacity: 1, scaleY: 1, duration: 0.4 }, 1.05);
  tl.to(f.clock, { v: 9.2, duration: 1.1, ease: "power2.inOut" }, 1.2);
  tl.to("#brand", { y: -40, opacity: 0, duration: 0.45, ease: "power2.in" }, 3.2);
  tl.to(["#intro .row span", "#about span"], { yPercent: -105, duration: 0.45, ease: "power2.in", stagger: 0.04 }, 3.2);
  return 3.5;
}

function today(t) {
  const [first, then] = ["today.morning", "today.checked"];
  const PLACE = column(16);
  // The line of the intro is the app's own: it comes to rest on it, and the page forms around it.
  const line = find(first, "section ol > li[aria-hidden]")[0];
  const track = line.firstElementChild.getBoundingClientRect();
  const s = PLACE[2];
  const LAND = { left: 129 + (track.x - PLACE[0]) * s, top: 201 + (track.y + track.height / 2 - PLACE[1]) * s, width: track.width * s, "--u": s, "--hour": `${12 * s}px`, "--time": "40px" };
  cam(PLACE, t, 0);
  show(first, t);
  tl.fromTo("#win", { y: 70, opacity: 0 }, { y: 0, opacity: 1, duration: 0.9, ease: "app" }, t + 0.2);
  tl.to("#day", { ...LAND, duration: 1, ease: "camera" }, t);
  tl.to("#day .now span", { opacity: 0, duration: 0.25, ease: "none" }, t + 0.45);
  f.head("today", 0, t + 0.45);
  enter(first, "h1, h1 + span", t + 0.6, { y: 10 }, 0.45);
  enter(first, "section ol > li.group", t + 0.95, { y: 6 }, 0.35);
  enter(first, "section ul > li", t + 0.8, { y: 10 }, 0.45);
  tl.fromTo(line, { opacity: 0 }, { opacity: 1, duration: 0.12, ease: "none", immediateRender: true }, t + 1);
  tl.set("#day", { opacity: 0 }, t + 1.14);
  appear([560, 330], t + 2.1);
  move(next(first), t + 2.2, 0.65);
  press(first, t + 3.0);
  show(then, t + 3.05);
  tl.fromTo(find(then, ".task-tick path")[0], { strokeDashoffset: 24 }, { strokeDashoffset: 0, duration: 0.3, ease: "power2.out", immediateRender: true }, t + 3.07);
  f.finish("agenda", t + 3.1);
  leave(t + 3.3, [70, 60]);
  return t + 4.45;
}

function chat(t) {
  // The day lifts out of the page and stays above it, and the app is all there.
  tl.set("#day", { opacity: 1 }, t);
  tl.to("#day", { ...SMALL, duration: 1, ease: "camera" }, t);
  tl.to("#day .now span", { opacity: 1, duration: 0.3, ease: "none" }, t + 0.6);
  cam(WIDE, t, 0.9);
  // To the space the way one goes there: by its name in the sidebar.
  move(f.spot("today.checked", "nav a[href^='/s/']"), t + 0.1, 0.8);
  press("today.checked", t + 1.05);
  show("chat.empty", t + 1.1, 0.16);
  f.head("chat", 10 + 5 / 60, t + 1.05, t + 0.95);
  hide(t + 1.3);
  cam(BOX, t + 1.45, 0.85);
  type("chat.typed", next("chat.empty").type, t + 2.2, 2.7);
  send("chat.loading", t + 5.35);
  cam(PAGE, t + 5.3, 0.85);
  f.note("chat", t + 5.5);
  show("chat.reading", t + 5.7);
  show("chat.tool-prep", t + 5.95);
  show("chat.tool-event", t + 6.2);
  show("chat.tool-task", t + 6.55);
  show("chat.writing", t + 6.9);
  stream("chat.writing", t + 6.9, 0.95);
  show("chat.answered", t + 7.9);
  // Both are where they belong.
  appear([640, 400], t + 8.2);
  move(next("chat.answered"), t + 8.3, 0.7);
  press("chat.answered", t + 9.1);
  show("chat.events", t + 9.15);
  f.slide("chat.events", "chat.answered", t + 9.15);
  leave(t + 9.4);
  cam([318, 222, 3], t + 9.35, 0.85);
  hide(t + 9.6);
  cut("chat.tasks", PAGE, t + 11.2);
  return t + 12.4;
}

function browser(t) {
  // The side bar is folded here: the column stands in the middle of the window.
  cut("browser.reading", [204, 105, 2.1], t);
  arrive("browser.reading", t + 0.1);
  f.head("browser", 13 + 20 / 60, t);
  f.note("browser", t + 0.6);
  show("browser.tool-open", t + 0.85);
  const small = "browser.laptop";
  show(small, t + 1.15);
  glide(small, t + 1.15);
  enter(small, ".laptop", t + 1.15, { y: 10 }, 0.26);
  tl.fromTo(find(small, ".laptop-lid"), { rotationX: -88 }, { rotationX: 0, duration: 0.62, ease: "app", immediateRender: true }, t + 1.3);
  appear([640, 440], t + 1.6);
  move(next(small), t + 1.7, 0.6);
  press(small, t + 2.45);
  // The window comes into view while its panel opens, then the camera goes to the panel.
  cam(WIDE, t + 2.4, 0.75);
  hide(t + 2.65);
  show("browser.front", t + 2.75, 0.1);
  tl.fromTo(find("browser.front", "aside"), { x: 600 }, { x: 0, duration: 0.4, ease: "app", immediateRender: true }, t + 2.75);
  tl.fromTo(find("browser.front", "main"), { x: 184 }, { x: 0, duration: 0.4, ease: "app", immediateRender: true }, t + 2.75);
  cam([560, 302, 2.6], t + 3.3, 0.85);
  // The agent's steps: it points, presses, and the next page is there.
  const steps = [
    ["browser.front-press", "browser.rooms", null, 3.85],
    ["browser.rooms-press", "browser.friday", "browser.front-press", 5.3],
    ["browser.friday-press", "browser.form", "browser.rooms-press", 6.8],
  ];
  for (const [push, page, before, at] of steps) {
    show(push, t + at);
    f.agent(push, before, t + at);
    show(page, t + at + 0.65);
  }
  show("browser.form-type", t + 7.75);
  show("browser.form-typed", t + 8.15);
  // The user takes over for a moment, and hands it back.
  appear([905, 505], t + 8.2);
  move(next("browser.form-typed"), t + 8.3, 0.6);
  press("browser.form-typed", t + 9.05);
  show("browser.mine", t + 9.1);
  move(next("browser.mine"), t + 9.3, 0.6);
  press("browser.mine", t + 10);
  show("browser.mine-ticked", t + 10.05);
  move(next("browser.mine-ticked"), t + 10.3, 0.6);
  press("browser.mine-ticked", t + 11);
  show("browser.handed-back", t + 11.05);
  hide(t + 11.2);
  // From here both are in one picture: what it asks, and the button it asks about.
  cam([14, 142, 1.8], t + 11.15, 0.9);
  show("browser.asking", t + 11.75);
  stream("browser.asking", t + 11.75, 0.55);
  show("browser.ask", t + 12.35);
  glide("browser.ask", t + 12.35);
  enter("browser.ask", "li:last-child .rounded-2xl.bg-card", t + 12.35);
  appear([420, 560], t + 13.15);
  move(next("browser.ask"), t + 13.25, 0.7);
  press("browser.ask", t + 14.4);
  show("browser.book-press", t + 14.45);
  glide("browser.book-press", t + 14.45);
  hide(t + 14.6);
  f.agent("browser.book-press", "browser.friday-press", t + 14.7);
  show("browser.booked", t + 15.45);
  show("browser.tool-event", t + 15.7);
  show("browser.writing", t + 15.95);
  stream("browser.writing", t + 15.95, 0.7);
  show("browser.answered", t + 16.7);
  return t + 17.95;
}

function files(t) {
  cut("files.list", PAGE, t);
  f.head("files", 15 + 40 / 60, t);
  appear([640, 420], t + 1.1);
  move(f.spot("files.list", "[role=tab]"), t + 1.2, 0.7);
  press("files.list", t + 2.05);
  show("files.chat-reading", t + 2.1);
  f.slide("files.chat-reading", "files.list", t + 2.1);
  arrive("files.chat-reading", t + 2.15);
  hide(t + 2.3);
  f.note("files", t + 2.4);
  show("files.chat-search", t + 2.75);
  show("files.chat-writing", t + 3.15);
  stream("files.chat-writing", t + 3.15, 1.3);
  show("files.chat-answered", t + 4.5);
  cam(ANSWER, t + 4.4, 0.95);
  // The same page of the same file, as the search has it.
  cut("files.passage", [318, 100, 3.4], t + 6.45);
  return t + 8.1;
}

function model(t) {
  // What the app itself says of it, among its other models.
  cut("model.settings", column(190), t);
  f.head("model", 17.5, t);
  cam([337, 196, 3.4], t + 0.6, 0.95);
  cut("model.empty", MENU, t + 2.85);
  appear([640, 430], t + 3.05);
  move(next("model.empty"), t + 3.15, 0.6);
  press("model.empty", t + 3.85);
  show("model.menu", t + 3.9);
  enter("model.menu", ".menu-motion", t + 3.9, { y: 6 }, 0.16);
  move(next("model.point"), t + 4.1, 0.65);
  show("model.point", t + 4.55);
  press("model.point", t + 5);
  show("model.picked", t + 5.05);
  hide(t + 5.3);
  send("model.loading", t + 5.85);
  cam(PAGE, t + 5.8, 0.85);
  f.note("model", t + 6.15);
  show("model.reading", t + 6.2);
  show("model.thinking-2", t + 6.5);
  show("model.thinking-9", t + 6.85);
  show("model.thinking-16", t + 7.2);
  show("model.writing", t + 7.55);
  stream("model.writing", t + 7.55, 1.2);
  show("model.answered", t + 8.8);
  return t + 10.1;
}

function secret(t) {
  cam(WIDE, t, 0.75);
  f.head("private", 19, t + 0.1);
  show("private.light", t + 0.5, 0.18);
  f.night("private", t + 1.1, 0.95);
  cam(MENU, t + 2.1, 0.8);
  appear([640, 430], t + 2.3);
  move(next("private.dark"), t + 2.35, 0.65);
  press("private.dark", t + 3.1);
  show("private.menu", t + 3.15);
  enter("private.menu", ".menu-motion", t + 3.15, { y: 6 }, 0.16);
  // The cloud's models are not on offer.
  cam([344, 334, 3.6], t + 3.45, 0.9);
  move([560, 512], t + 3.5, 0.8);
  hide(t + 5.2);
  cut("private.reading", PAGE, t + 5.5);
  arrive("private.reading", t + 5.55);
  f.note("private", t + 5.8);
  show("private.search", t + 6);
  show("private.writing", t + 6.35);
  stream("private.writing", t + 6.35, 0.7);
  show("private.answered", t + 7.1);
  cam(ANSWER, t + 7, 0.95);
  return t + 9.1;
}

function control(t) {
  f.lift("control.ask", "control", 21 + 10 / 60, t, 0.85);
  cam([326, 84, 3], t + 0.95, 0.9);
  appear([600, 300], t + 2.3);
  move(next("control.ask"), t + 2.6, 0.7);
  press("control.ask", t + 3.6);
  show("control.approved", t + 3.65);
  // Where the changes are kept, by its name in the sidebar.
  cam(WIDE, t + 3.85, 0.75);
  move(next("control.approved"), t + 4, 0.75);
  press("control.approved", t + 4.9);
  show("control.ledger", t + 4.95, 0.16);
  f.line("undo", t + 5.1);
  cam(column(214), t + 5.1, 0.85);
  move(next("control.ledger"), t + 5.45, 0.85);
  press("control.ledger", t + 6.8);
  show("control.undone", t + 6.85);
  leave(t + 7.05, [-300, 30]);
  hide(t + 7.5);
  return t + 8.4;
}

function anywhere(t) {
  cut("quick.today-before", [588 - 832 / 2.3, 27, 2.3], t);
  f.head("quick", 22, t);
  show("quick.bar", t + 0.6);
  enter("quick.bar", ".shade-in", t + 0.6, {}, 0.17);
  enter("quick.bar", ".pop-in", t + 0.6, { y: -8, scale: 0.985 }, 0.2);
  type("quick.bar-typing", next("quick.bar").type, t + 1, 2, "[role=combobox]", "quick.bar-typed");
  // It says what the line will make once the keys rest.
  show("quick.bar-typed", t + 3.2);
  show("quick.made", t + 4.15);
  cam(column(16), t + 4.15, 0.8);
  tl.fromTo("#day .laptop", { scale: 0 }, { scale: 1, duration: 0.45, ease: "back.out(2)" }, t + 4.5);
  // What the connections brought, and where it went.
  cut("anywhere.synced", column(214), t + 5.8);
  f.head("links", 0, t + 5.9);
  cut("anywhere.tasks", PAGE, t + 7.9);
  const rows = find("anywhere.tasks", "main ul > li");
  enter("anywhere.tasks", [rows[2], rows[4]], t + 8.2, { y: 12 }, 0.4);
  return t + 9.6;
}

function outro(t) {
  f.clear(t);
  tl.to("#win", { y: 900, duration: 0.8, ease: "power3.in" }, t);
  tl.to("#day", { ...LARGE, duration: 1, ease: "camera" }, t + 0.3);
  tl.to(f.clock, { v: 24, duration: 1.05, ease: "power2.inOut" }, t + 0.45);
  f.finish("laptop", t + 0.98);
  f.finish("graph", t + 1.09);
  // The day folds into the logo: its hours go into the line, the line runs in behind the mark,
  // and the mark opens.
  tl.to("#day .hour span, #day .now span", { opacity: 0, duration: 0.25, ease: "none" }, t + 1.55);
  tl.to("#day .bar", { scaleX: 0, duration: 0.3, ease: "power2.in" }, t + 1.55);
  tl.to("#day .dot", { scale: 0, duration: 0.25, ease: "power2.in" }, t + 1.55);
  tl.to("#day", { left: 174, top: 242, width: 0, duration: 0.75, ease: "power3.inOut" }, t + 1.7);
  tl.to("#day .now", { scaleY: 92 / 48.6, duration: 0.3, ease: "power2.out" }, t + 2.25);
  tl.set("#brand", { y: 0, opacity: 1 }, t + 2.45);
  tl.fromTo("#brand svg", { clipPath: "inset(0% 50% 0% 50%)" }, { clipPath: "inset(0% 0% 0% 0%)", duration: 0.6, ease: "expo.out" }, t + 2.45);
  tl.to("#day", { opacity: 0, duration: 0.15, ease: "none" }, t + 2.5);
  tl.fromTo("#brand span", { opacity: 0, x: -14 }, { opacity: 1, x: 0, duration: 0.5 }, t + 2.45);
  tl.fromTo("#outro .row span", { yPercent: 105 }, { yPercent: 0, duration: 0.9, ease: "expo.out", stagger: 0.1 }, t + 2.5);
  tl.fromTo("#kept span", { yPercent: 105 }, { yPercent: 0, duration: 0.8, ease: "expo.out" }, t + 2.75);
  tl.fromTo("#address", { opacity: 0 }, { opacity: 1, duration: 0.4, ease: "none" }, t + 2.75);
  return t + 6.3;
}

async function start() {
  await f.load();
  await document.fonts.ready;
  gsap.set([".head h2 span", ".head p span", ".big .row span", ".about span"], { yPercent: 105 });
  gsap.set(".world", place(WIDE));
  gsap.set("#win", { opacity: 0 });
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
