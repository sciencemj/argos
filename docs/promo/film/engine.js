// The film's stage: the app's states in iframes, one camera, one pointer, one ribbon, and the
// moves the scenes are made of. Every look is a function of the timeline's time, so a jump to
// any time gives the right picture: what GSAP cannot tween goes through setters (`live`).
import { scroll, standalone } from "../stage/page.mjs";
import { keystrokes } from "./keys.js";

const { gsap } = window;
/** The ribbon's place in the intro and outro, and in the header. */
export const LARGE = { left: 128, top: 852, width: 1664, "--u": 2 };
export const SMALL = { left: 1232, top: 96, width: 560, "--u": 1 };
/** Where the now-mark stands at seven in the evening. */
const MARK = `at ${SMALL.left + (SMALL.width * 11) / 16}px ${SMALL.top}px`;
/** The app's tokens in its two themes. */
const LIGHT = { "--page": "#f7f7f7", "--ink": "#000000", "--meta": "#6b6b6b", "--line-soft": "#e7e7e6", "--inset": "#ebebea", "--past": "#b2b2b2", "--busy": "#484758" };
const DARK = { "--page": "#1c1c27", "--ink": "#ffffff", "--meta": "#9494a2", "--line-soft": "#2f2f40", "--inset": "#2a2a3a", "--past": "#5a5a6e", "--busy": "#c6c6d0" };
const $ = (query, root = document) => root.querySelector(query);

export const tl = gsap.timeline({ paused: true, defaults: { ease: "power3.out", lazy: false, immediateRender: false, force3D: false } });
export const WIDE = [0, 0, 1664 / 1200];
gsap.registerEase("app", bezier(0.2, 0.8, 0.2, 1));
gsap.registerEase("camera", bezier(0.5, 0, 0.12, 1));

function bezier(x1, y1, x2, y2) {
  const at = (a, b, t) => 3 * a * t * (1 - t) ** 2 + 3 * b * t * t * (1 - t) + t ** 3;
  return (x) => {
    let [low, high] = [0, 1];
    for (let i = 0; i < 24; i++) {
      const mid = (low + high) / 2;
      if (at(x1, x2, mid) < x) low = mid;
      else high = mid;
    }
    return x <= 0 ? 0 : x >= 1 ? 1 : at(y1, y2, low);
  };
}

/** A value the timeline can tween whose every change paints. */
const live = (value, paint) => ({
  get v() {
    return value;
  },
  set v(next) {
    value = next;
    paint(next);
  },
});

// The app's states -----------------------------------------------------------------------------

/** The states the frame turns dark with, and back. */
const [DUSK, DAWN] = ["private.dark", "private.answered"];
let shot;
const frames = {};

export async function load() {
  const packed = Uint8Array.from(atob($("#shot").textContent), (c) => c.charCodeAt(0));
  const stream = new Blob([packed]).stream().pipeThrough(new DecompressionStream("gzip"));
  shot = await new Response(stream).json();
  await Promise.all([...shot.order.map((name) => open(name)), open(DUSK, "#night .world"), open(DAWN, "#night .world")]);
}
/** A state as the app left it, in an iframe of its own. */
async function open(name, world = "#world") {
  const state = shot.states[name];
  const frame = document.createElement("iframe");
  frame.setAttribute("sandbox", "allow-same-origin");
  frame.tabIndex = -1;
  frame.title = name;
  Object.assign(frame.style, { width: `${state.width}px`, height: `${state.height}px` });
  await new Promise((done) => {
    frame.onload = done;
    frame.srcdoc = standalone(shot, state);
    $(world).insertBefore(frame, $(`${world} > .hand`));
  });
  const doc = frame.contentDocument;
  await doc.fonts.ready;
  await Promise.all([...doc.images].map((image) => image.decode().catch(() => {})));
  scroll(doc);
  if (world === "#world") frames[name] = { frame, doc, state, works: doc.querySelectorAll(".working-text"), dots: doc.querySelectorAll(".busy-dot") };
}
export const doc = (name) => frames[name].doc;
export const find = (name, query) => {
  const all = [...doc(name).querySelectorAll(query)];
  if (!all.length) throw new Error(`${name}: nothing matches ${query}`);
  return all;
};
/** Where something is in a state, in the window's own pixels. */
export const spot = (name, query, i = 0) => ({ at: find(name, query).at(i).getBoundingClientRect() });
/** What was done in the app to leave this state (shoot.mjs): where, and what was typed. */
export const next = (name, i = 0) => frames[name].state.then[i];
const middle = ({ x, y, width, height }) => [x + width / 2, y + height / 2];

let now; // the state on screen while the timeline is being written, and the one before it
let was;
/** Cuts, or fades within `fade` seconds, to another state of the app. */
export function show(name, t, fade = 0) {
  const { frame } = frames[name];
  tl.set(frame, { visibility: "visible" }, t);
  if (fade) tl.fromTo(frame, { opacity: 0 }, { opacity: 1, duration: fade, ease: "none" }, t);
  if (now) tl.set(frames[now].frame, { visibility: "hidden" }, t + fade);
  [was, now] = [now, name];
}
/** The app's own entrances (rise-in, sent-in, pop-in, panel-in), driven by the film's clock. */
export function enter(name, query, t, from = { y: 8 }, duration = 0.24) {
  const to = Object.fromEntries(Object.keys(from).map((key) => [key, key === "scale" ? 1 : 0]));
  // Hidden from the start: the state it belongs to may be on screen a moment earlier.
  tl.fromTo(find(name, query), { ...from, opacity: 0 }, { ...to, opacity: 1, duration, ease: "app", immediateRender: true }, t);
}
/** The line under the chosen tab slides over from where it was in the state before. */
export function slide(name, before, t) {
  const [from, to] = [before, name].map((one) => find(one, "[role=tablist] > span")[0].getBoundingClientRect());
  tl.fromTo(find(name, "[role=tablist] > span"), { left: from.x - to.x, width: from.width }, { left: 0, width: to.width, duration: 0.2, ease: "app", immediateRender: true }, t);
}
/** The agent's own pointer moves over the page to what it presses, and the press rings. */
export function agent(name, before, t) {
  const spot = (one) => (({ left, top }) => ({ left, top }))(find(one, ".browser-pointer")[0].style);
  const [to, pointer, ping] = [spot(name), find(name, ".browser-pointer"), find(name, ".browser-ping")];
  if (before) tl.fromTo(pointer, spot(before), { ...to, duration: 0.36, ease: "app", immediateRender: true }, t);
  else tl.fromTo(pointer, { opacity: 0 }, { opacity: 1, duration: 0.18, ease: "none", immediateRender: true }, t);
  tl.fromTo(ping, { scale: 0.4, opacity: 0.99 }, { scale: 2, opacity: 0, duration: 0.6, ease: "power1.out" }, t + 0.32);
}
/** Waiting text shimmers and the busy dot breathes as they do in the app. */
const pulse = live(0, (t) => {
  const sweep = gsap.parseEase("sine.inOut")((t % 2.4) / 2.4);
  const breath = 0.675 + 0.325 * Math.cos((t / 1.8) * 2 * Math.PI);
  for (const { works, dots } of Object.values(frames)) {
    for (const el of works) el.style.backgroundPosition = `${100 - 100 * sweep}% 50%`;
    for (const el of dots) el.style.opacity = breath;
  }
});

// Camera -----------------------------------------------------------------------------------------

export const place = ([x, y, s]) => ({ x: -x * s, y: -y * s, scale: s });
/** A place for the camera is the point of the window at the frame's top left corner, and the scale. */
export const cam = (to, t, duration = 0.9, ease = "camera") => tl.to("#world", { ...place(to), duration, ease }, t);
/** The app's text column, large, from the window's `y` down. */
export const column = (y, s = 2.1, middle = 712) => [middle - 832 / s, y, s];

// Pointer and keys -------------------------------------------------------------------------------

const seeded = (seed) => () => {
  seed = (seed * 16807) % 2147483647;
  return seed / 2147483647;
};
let hand = [700, 420];
export const hide = (t) => tl.to("#hand", { opacity: 0, duration: 0.2, ease: "none" }, t);
export function appear(at, t) {
  hand = at;
  tl.set("#hand", { x: at[0], y: at[1] }, t);
  tl.to("#hand", { opacity: 1, duration: 0.2, ease: "none" }, t);
}
/** To the middle of what was pressed there. The two axes ease apart, which bends the path. */
export function move(to, t, duration = 0.7) {
  const [x, y] = Array.isArray(to) ? to : middle(to.at);
  const [first, second] = Math.abs(x - hand[0]) > Math.abs(y - hand[1]) ? ["power2.inOut", "power3.inOut"] : ["power3.inOut", "power2.inOut"];
  tl.to("#hand", { x, duration, ease: first }, t);
  tl.to("#hand", { y, duration, ease: second }, t);
  hand = [x, y];
}
/** Hover, then press what is under the pointer in `name`, `t` being the moment it gives way. */
export function press(name, t, hover = 0.2) {
  const target = doc(name).elementFromPoint(...hand)?.closest("button, a, label, li, input");
  for (const [flag, from] of [["data-is-hover", t - hover], ["data-is-active", t]]) {
    const on = live(0, (v) => {
      for (let el = target; el; el = el.parentElement) el.toggleAttribute(flag, v > 0.5);
    });
    tl.set(on, { v: 1 }, from);
    tl.set(on, { v: 0 }, t + 0.5);
  }
  tl.to("#hand svg", { scale: 0.82, duration: 0.09, ease: "power2.out" }, t - 0.05);
  tl.to("#hand svg", { scale: 1, duration: 0.22 }, t + 0.09);
  tl.fromTo("#hand i", { scale: 0.3, opacity: 0.5 }, { scale: 1.25, opacity: 0, duration: 0.45, ease: "power2.out" }, t);
}
/** Types what was typed there, with a person's rhythm and a caret, and ends at `t + duration`. */
export function type(name, text, t, duration, query = "textarea") {
  const [field] = find(name, query);
  const steps = keystrokes(text);
  const random = seeded(steps.length * 7919);
  const ends = [];
  let sum = 0;
  for (const [i, step] of steps.entries()) ends.push((sum += (0.55 + random() * 0.9) * (/[ .?,]$/.test(steps[i - 1] ?? "") ? 2.1 : 1) * (step.length === steps[i - 1]?.length ? 0.8 : 1)));
  const page = doc(name);
  const { paddingLeft, font, letterSpacing, color } = page.defaultView.getComputedStyle(field);
  const ruler = page.createElement("span");
  ruler.style.cssText = `position:fixed;visibility:hidden;white-space:pre;font:${font};letter-spacing:${letterSpacing}`;
  page.body.append(ruler);
  const widths = steps.map((step) => {
    ruler.textContent = step;
    return ruler.getBoundingClientRect().width;
  });
  ruler.remove();
  const box = field.getBoundingClientRect();
  const caret = page.createElement("i");
  caret.style.cssText = `position:fixed;z-index:99;width:1.5px;height:19px;background:${color};left:${box.x + Number.parseFloat(paddingLeft)}px;top:${box.y + box.height / 2 - 9.5}px;visibility:hidden`;
  page.body.append(caret);
  const typed = live(1, (v) => {
    const count = ends.filter((end) => end <= v * sum + 1e-6).length;
    field.value = steps[count - 1] ?? "";
    caret.style.transform = `translateX(${count ? widths[count - 1] + 0.5 : 0}px)`;
  });
  tl.set(caret, { visibility: "visible" }, t - 0.01);
  tl.fromTo(typed, { v: 0 }, { v: 1, duration, ease: "none", immediateRender: true }, t);
}
/** The answer arrives as it does in the app: more text at every step, the rest follows below. */
export function stream(name, t, duration) {
  const said = (one) => [...doc(one).querySelectorAll("ol.content-in > li:last-child > div .select-text")].at(-1);
  const answer = said(name);
  const page = doc(name);
  const walk = page.createTreeWalker(answer, 4);
  const texts = [];
  while (walk.nextNode()) if (walk.currentNode.data.trim()) texts.push([walk.currentNode, walk.currentNode.data]);
  const blocks = [...answer.querySelectorAll("p, ul, ol, li, br")];
  const total = texts.reduce((sum, [, text]) => sum + text.length, 0);
  const before = said(was)?.textContent ?? "";
  const kept = answer.textContent.startsWith(before) ? before.length : 0;
  const written = live(1, (v) => {
    let left = Math.round(kept + v * (total - kept));
    for (const [node, text] of texts) {
      node.data = text.slice(0, Math.max(0, left));
      left -= text.length;
    }
    for (const el of blocks) {
      let after = el;
      if (el.tagName === "BR") while (after && !after.textContent.trim()) after = after.nextSibling;
      el.style.display = after?.textContent ? "" : "none";
    }
    scroll(page); // it stays at the bottom while it grows
  });
  tl.fromTo(written, { v: 0 }, { v: 1, duration, ease: "none", immediateRender: true }, t);
}
/** Sends what was typed: the field empties and the message is in the conversation. */
export function send(name, t) {
  show(name, t);
  const [bubble] = find(name, "ol.content-in > li:last-child > p");
  tl.fromTo(bubble, { y: 10, scale: 0.97, opacity: 0, transformOrigin: "100% 100%" }, { y: 0, scale: 1, opacity: 1, duration: 0.26, ease: "app", immediateRender: true }, t);
  enter(name, "ol.content-in > li:last-child > div", t + 0.12);
}

// The ribbon and the header ----------------------------------------------------------------------

const FROM = 8;
const across = (hour) => `${((hour - FROM) / (24 - FROM)) * 100}%`;
const all = (query) => document.querySelectorAll(query);
const EVENTS = [[10.5, 11.75], [14, 15], [19.5, 21]];
const DUES = { agenda: 13, laptop: 23, graph: 23.5 };
export const clock = live(FROM, (hour) => {
  const minutes = Math.round(hour * 60);
  const time = [Math.floor(minutes / 60), minutes % 60].map((n) => String(n).padStart(2, "0")).join(":");
  for (const now of all(".now")) {
    now.style.left = across(hour);
    now.firstChild.textContent = time;
  }
  for (const bar of all(".bar")) bar.classList.toggle("past", Number(bar.dataset.end) <= hour);
});
/** The same day as in the app: events as bars, due times as rings. */
export function ribbon() {
  const bars = EVENTS.map(([from, to]) => `<i class="bar" data-end="${to}" style="left:${across(from)};width:${((to - from) / (24 - FROM)) * 100}%"></i>`);
  const rings = Object.entries(DUES).map(([id, at]) => `<i class="dot ${id}" style="left:${across(at)}"></i>`);
  const hours = [8, 12, 16, 20, 24].map((hour) => `<div class="hour" style="left:${across(hour)}"><span>${hour}</span></div>`);
  $("#day").innerHTML = `<i class="track"></i>${bars.join("")}${rings.join("")}${hours.join("")}<i class="now"><span></span></i>`;
  clock.v = FROM;
  gsap.set(".hour span", { xPercent: (i) => [0, -50, -50, -50, -100][i] });
  gsap.set("#film", LIGHT);
  gsap.set("#night", DARK);
}
/** A due time on the ribbon is done, as the app shows it. */
export function finish(id, t) {
  const done = live(0, (v) => {
    for (const ring of all(`.${id}`)) ring.classList.toggle("past", v > 0.5);
  });
  tl.set(done, { v: 1 }, t);
}
const up = (query, t) => tl.fromTo(query, { yPercent: 105 }, { yPercent: 0, duration: 0.7, ease: "expo.out" }, t);
const away = (query, t) => tl.to(query, { yPercent: -105, duration: 0.36, ease: "power2.in" }, t);
let titled;
/** The scene's title and line, and the time of day travelling to its hour. */
export function head(scene, hour, t) {
  const title = `#head-${scene} h2 span`;
  const line = `#head-${scene} p span`;
  if (titled) for (const old of titled) if ($(old)) away(old, t - 0.3);
  if ($(title)) up(title, t + 0.06);
  up(line, t + ($(title) ? 0.16 : 0.06));
  titled = [title, line];
  if (hour) tl.to(clock, { v: hour, duration: 1.1, ease: "power2.inOut" }, t - 0.2);
}
/** Only the line under the title changes. */
export function line(scene, t) {
  away(titled[1], t - 0.3);
  up(`#head-${scene} p span`, t + 0.06);
  titled = [titled[0], `#head-${scene} p span`];
}
export function clear(t) {
  for (const old of titled) away(old, t);
}
/** The answer that starts here took longer in real life. */
export function note(from, to) {
  tl.to("#note", { opacity: 1, duration: 0.3, ease: "none" }, from);
  tl.to("#note", { opacity: 0, duration: 0.3, ease: "none" }, to);
}
/** Night falls: the dark frame spreads from the now-mark, over the light one. */
export function night(scene, t, duration) {
  const layer = $("#night");
  const copies = [$(`#head-${scene}`), $("#day")].map((el) => layer.appendChild(el.cloneNode(true)));
  for (const el of copies) el.removeAttribute("id");
  gsap.set(copies[0].querySelectorAll("span"), { yPercent: 0 });
  gsap.set(copies[1], SMALL);
  gsap.set(copies[1].querySelectorAll(".now, .hour span"), { opacity: 1 });
  gsap.set(copies[1].querySelectorAll(".track, .bar, .dot:not(.laptop)"), { scale: 1 });
  tl.set(layer.querySelector(`iframe[title="${DUSK}"]`), { visibility: "inherit" }, t);
  tl.set(layer, { visibility: "visible" }, t);
  tl.fromTo(layer, { clipPath: `circle(0px ${MARK})` }, { clipPath: `circle(1900px ${MARK})`, duration, ease: "power2.inOut" }, t);
  show(DUSK, t + duration);
  tl.set("#film", DARK, t + duration);
  tl.set(layer, { visibility: "hidden" }, t + duration);
}
/** And lifts: it draws back into the mark, and `name` is there in the light, `to` being where
 * the camera stood. */
export function lift(name, to, t, duration) {
  const layer = $("#night");
  const [dusk, dawn] = [DUSK, DAWN].map((one) => layer.querySelector(`iframe[title="${one}"]`));
  tl.set(dusk, { visibility: "hidden" }, t);
  tl.set(dawn, { visibility: "inherit" }, t);
  tl.set(layer.querySelector(".world"), place(to), t);
  tl.set("#world", place(WIDE), t);
  tl.set("#film", LIGHT, t);
  show(name, t);
  tl.set(layer, { visibility: "visible" }, t);
  tl.fromTo(layer, { clipPath: `circle(1900px ${MARK})` }, { clipPath: `circle(0px ${MARK})`, duration, ease: "power2.inOut" }, t);
  tl.set(layer, { visibility: "hidden" }, t + duration);
}
/** Closes the film at `t`. */
export function end(t) {
  tl.fromTo(pulse, { v: 0 }, { v: t, duration: t, ease: "none" }, 0);
}
