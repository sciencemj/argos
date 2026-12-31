// What happens inside the app's windows: its states in iframes, the pointer, typing, answers
// that stream, and the moves from one window to the next. The space they stand in is space.js.
// Every look is a function of the timeline's time, so a jump to any time gives the right
// picture: what GSAP cannot tween goes through setters (`live`).
import { scroll, standalone } from "../stage/page.mjs";
import { keystrokes } from "./keys.js";
import { Body, cam, dusk, H, motion, paint, Slab, slabs, sway, THICK, view, W } from "./space.js";

export { cam, motion, THICK };
const { gsap } = window;
const $ = (query, root = document) => root.querySelector(query);

gsap.config({ force3D: false });
export const tl = gsap.timeline({ paused: true, defaults: { ease: "power3.out", lazy: false, immediateRender: false } });
gsap.registerEase("app", bezier(0.2, 0.8, 0.2, 1));
gsap.registerEase("glide", bezier(0.45, 0, 0.15, 1)); // the camera: leaves softly, takes its time to arrive
gsap.registerEase("rise", bezier(0.3, 0, 0.1, 1));
gsap.registerEase("drop", bezier(0.5, 0, 0.6, 1)); // what falls into place
gsap.registerEase("land", bezier(0.25, 0.7, 0.3, 1.04)); // comes down and settles with a touch of weight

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
const live = (value, set) => ({
  get v() {
    return value;
  },
  set v(next) {
    value = next;
    set(next);
  },
});

/** What there is to hear and when, for sound/: the film only writes it down. */
export const cues = [];
export const cue = (kind, t, more) => cues.push({ kind, t, ...more });

// The app's states -------------------------------------------------------------------------------

let shot;
const frames = {};
/** Only a part of the document, on nothing. */
const ALONE = "html,body{background:transparent!important;visibility:hidden!important}[data-part]{visibility:visible!important}";

/** Opens the windows of `plan`: `{ name: { states, parts: { name: { q, in, card, round } } } }`.
 * A part is what can rise off the page: the same state once more with only that element in it,
 * for the states `in` which it does.
 * A window with `again` shows a state that another window has too, and whose own it stays. */
export async function load(plan) {
  const packed = Uint8Array.from(atob($("#shot").textContent), (c) => c.charCodeAt(0));
  const stream = new Blob([packed]).stream().pipeThrough(new DecompressionStream("gzip"));
  shot = await new Response(stream).json();
  const sheet = URL.createObjectURL(new Blob([shot.css], { type: "text/css" })); // one text for all the iframes
  const jobs = [];
  for (const [name, { states, parts = {}, again = false, ...pose }] of Object.entries(plan)) {
    const slab = Object.assign(new Slab(name, pose, parts), { again });
    for (const one of states) {
      const copies = Object.entries(parts).filter(([, part]) => !part.in || part.in.includes(one));
      jobs.push(open(slab, one, [null, ...copies.map(([key]) => key)], parts, sheet));
    }
  }
  await Promise.all(jobs);
}
/** A state as the app left it, in an iframe of its own, and one for each part that can rise. */
async function open(slab, name, copies, parts, sheet) {
  const state = shot.states[name];
  const page = standalone({ css: state.faces.map((i) => shot.faces[i]).join("\n"), fonts: [sheet], assets: shot.assets }, state);
  const docs = await Promise.all(
    copies.map(async (part) => {
      const frame = document.createElement("iframe");
      frame.setAttribute("sandbox", "allow-same-origin");
      frame.tabIndex = -1;
      frame.title = name;
      Object.assign(frame.style, { width: `${state.width}px`, height: `${state.height}px`, visibility: "hidden" });
      const html = part ? page.replace("</head>", () => `<style>${ALONE}</style></head>`) : page;
      await new Promise((done) => {
        frame.onload = done;
        frame.srcdoc = html;
        if (part) slab.parts[part].el.append(frame);
        else slab.face.insertBefore(frame, slab.under);
      });
      const doc = frame.contentDocument;
      // An iframe of another color scheme than the page around it gets an opaque ground.
      frame.style.colorScheme = doc.defaultView.getComputedStyle(doc.documentElement).colorScheme;
      await doc.fonts.ready;
      // The letters it passes through while it is typed are not in the text: `type` measures them.
      const typed = [...doc.querySelectorAll("textarea, input")].filter(({ value }) => value);
      await Promise.all(typed.map((field) => doc.fonts.load(doc.defaultView.getComputedStyle(field).font, keystrokes(field.value).join(""))));
      await Promise.all([...doc.images].map((image) => image.decode().catch(() => {})));
      scroll(doc);
      const marks = {};
      for (const [key, { q, i = 0 }] of Object.entries(parts)) marks[key] = [...doc.querySelectorAll(q)].at(i);
      if (part && !marks[part]) throw new Error(`${name}: no ${part} (${parts[part].q})`);
      marks[part]?.setAttribute("data-part", "");
      return { frame, doc, marks, part };
    }),
  );
  for (const one of docs.slice(1)) {
    one.rect = docs[0].marks[one.part].getBoundingClientRect();
    one.radius = one.doc.defaultView.getComputedStyle(one.marks[one.part]).borderRadius;
    slab.parts[one.part].docs[name] = one;
  }
  slab.states[name] = docs;
  if (slab.again) return;
  const each = (query) => docs.flatMap(({ doc }) => [...doc.querySelectorAll(query)]);
  frames[name] = { slab, state, docs, works: each(".working-text"), dots: each(".busy-dot, .browser-busy") };
}
/** What matches in a state's page. */
export const find = (name, query) => {
  const all = [...frames[name].docs[0].doc.querySelectorAll(query)];
  if (!all.length) throw new Error(`${name}: nothing matches ${query}`);
  return all;
};
/** The same in the page and in the copies its parts are shown by: what moves, moves in all. */
export const each = (name, query) => {
  const all = frames[name].docs.flatMap(({ doc }) => [...doc.querySelectorAll(query)]);
  if (!all.length) throw new Error(`${name}: nothing matches ${query}`);
  return all;
};
/** Where something is in a state, in the window's own pixels. */
export const spot = (name, query, i = 0) => ({ at: find(name, query).at(i).getBoundingClientRect() });
/** What was done in the app to leave this state (shoot.mjs): where, and what was typed. */
export const next = (name, i = 0) => frames[name].state.then[i];

let was; // the state before the last one that was shown, in the same window
/** Cuts, or fades within `fade` seconds, to another state of a window. */
export function show(name, t, fade = 0) {
  const { shows } = frames[name].slab;
  was = shows.at(-1)?.name;
  shows.push({ name, t, fade });
  cue("show", t, { name });
}
/** Takes a window out of the space. */
export const remove = (window, t) => slabs[window].shows.push({ name: null, t });
/** The app's own entrances (rise-in, sent-in, pop-in, panel-in), driven by the film's clock. */
export function enter(name, query, t, from = { y: 8 }, duration = 0.24) {
  const to = Object.fromEntries(Object.keys(from).map((key) => [key, key === "scale" ? 1 : 0]));
  // Hidden from the start: the state it belongs to may be on screen a moment earlier.
  tl.fromTo(each(name, query), { ...from, opacity: 0 }, { ...to, opacity: 1, duration, ease: "app", immediateRender: true }, t);
}
/** The conversation scrolls to where this state has it, from where the one before had it. */
export function glide(name, t) {
  const top = (one) => Number((one && $("[data-scroller][data-scroll]", frames[one].docs[0].doc)?.dataset.scroll.split(",")[1]) || 0);
  const [from, to, all] = [top(was), top(name), each(name, "[data-scroller]")];
  const at = live(to, (v) => all.forEach((el) => el.scrollTo({ top: v, behavior: "instant" })));
  tl.fromTo(at, { v: from }, { v: to, duration: 0.35, ease: "app", immediateRender: true }, t);
}
/** The agent's own pointer moves over the page to what it presses, from where the state `before`
 * this one has it, and the press rings. */
export function agent(name, before, t) {
  const spot = (one) => (({ left, top }) => ({ left, top }))(find(one, ".browser-pointer")[0].style);
  cue("agent", t + 0.32, { name });
  const [to, pointer, ping] = [spot(name), each(name, ".browser-pointer"), each(name, ".browser-ping")];
  if (before) tl.fromTo(pointer, spot(before), { ...to, duration: 0.36, ease: "app", immediateRender: true }, t);
  else tl.fromTo(pointer, { opacity: 0 }, { opacity: 1, duration: 0.18, ease: "none", immediateRender: true }, t);
  tl.fromTo(ping, { scale: 0.4, opacity: 0.99 }, { scale: 2, opacity: 0, duration: 0.6, ease: "power1.out" }, t + 0.32);
}
/** Waiting text shimmers and the busy dot breathes as they do in the app. */
function pulse(t) {
  const sweep = gsap.parseEase("sine.inOut")((t % 2.4) / 2.4);
  const breath = 0.675 + 0.325 * Math.cos((t / 1.8) * 2 * Math.PI);
  for (const slab of Object.values(slabs)) {
    const shown = slab.at(t);
    if (!shown) continue;
    for (const el of frames[shown.name].works) el.style.backgroundPosition = `${100 - 100 * sweep}% 50%`;
    for (const el of frames[shown.name].dots) el.style.opacity = breath;
  }
}
/** The picture at the timeline's time: call it whenever that has changed. */
export function draw() {
  pulse(tl.time());
  paint(tl.time());
}

// Parts that rise --------------------------------------------------------------------------------

/** Moves a part of a window: `z` is its height off the page, 0 its place in it. */
export function lift(window, part, to, t, duration = 0.6, ease = "rise") {
  slabs[window].parts[part].pose.to(to, t, duration, ease);
  cue("lift", t, { window, part, z: to.z, duration, ease });
}
/** What stands in the message box of the state `typed` is sent: the bubble of `state` rises from
 * those words, its ground comes up under them, and it flies to its place in the conversation.
 * The box says nothing until it has left. */
export function send(window, typed, state, t) {
  const { bubble, box } = slabs[window].parts;
  const [field, sent] = [find(typed, "textarea")[0], bubble.docs[state]];
  const said = sent.marks.bubble;
  const inside = (el) => {
    const { left, top } = el.getBoundingClientRect();
    const { paddingLeft, paddingTop, lineHeight } = el.ownerDocument.defaultView.getComputedStyle(el);
    return [left + Number.parseFloat(paddingLeft), top + Number.parseFloat(paddingTop) + Number.parseFloat(lineHeight) / 2];
  };
  const [[x, y], [toX, toY]] = [inside(field), inside(said)];
  show(state, t);
  lift(window, "bubble", { z: box.pose.at(t).z + 8, x: x - toX, y: y - toY }, t, 0);
  lift(window, "bubble", { x: 0, y: 0 }, t, 0.7, "power3.inOut");
  lift(window, "bubble", { z: 40 }, t + 0.25, 0.5, "power2.inOut");
  lift(window, "box", { z: 0 }, t, 0.45);
  const { backgroundColor } = said.ownerDocument.defaultView.getComputedStyle(said);
  const ground = live(1, (v) => (said.style.backgroundColor = `color-mix(in srgb, ${backgroundColor} ${v * 100}%, transparent)`));
  tl.fromTo(ground, { v: 0 }, { v: 1, duration: 0.2, ease: "none", immediateRender: true }, t + 0.05);
  tl.fromTo(each(state, "textarea"), { opacity: 0 }, { opacity: 1, duration: 0.15, ease: "none", immediateRender: true }, t + 0.2);
}
/** Turns or moves a whole window. */
export const turn = (window, to, t, duration = 0.9, ease = "glide") => slabs[window].pose.to(to, t, duration, ease);
/** A pose given from where the window `window` comes to stand. */
export const by = (window, { x = 0, y = 0, z = 0, ...pose } = {}) => {
  const { end } = slabs[window].pose;
  return { ...pose, x: end.x + x, y: end.y + y, z: end.z + z };
};
/** Where a window is from the start, before it is seen. */
export const place = (window, pose) => [slabs[window].pose.rest, slabs[window].pose.end].forEach((value) => Object.assign(value, pose));

// Pointer and keys -------------------------------------------------------------------------------

const seeded = (seed) => () => {
  seed = (seed * 16807) % 2147483647;
  return seed / 2147483647;
};
let holder; // the window the pointer is over: it lives in that window's plane, or on a part of it
export const hide = (t) => holder.pointer.to({ o: 0 }, t, 0.2, "none");
export function appear(window, [x, y], t, part) {
  holder = slabs[window];
  const rides = Object.fromEntries(Object.keys(holder.parts).map((key) => [key, key === part ? 1 : 0]));
  Object.assign(holder.pointer.rest, Object.fromEntries(Object.keys(rides).map((key) => [key, 0])));
  holder.pointer.set({ x, y, ...rides }, t).to({ o: 1 }, t, 0.2, "none");
}
/** To what was pressed there, on its lower right so that its label stays in sight, rising to
 * the `part` it is on. The two axes ease apart, which bends the path. */
export function move(to, t, duration = 0.7, part = null) {
  const { pointer, parts } = holder;
  const [x, y] = Array.isArray(to) ? to : [to.at.x + to.at.width * 0.72, to.at.y + to.at.height * 0.72];
  const far = Math.abs(x - pointer.end.x) > Math.abs(y - pointer.end.y);
  pointer.to({ x }, t, duration, far ? "power2.inOut" : "power3.inOut");
  pointer.to({ y }, t, duration, far ? "power3.inOut" : "power2.inOut");
  const rides = Object.fromEntries(Object.keys(parts).map((key) => [key, key === part ? 1 : 0]));
  pointer.to(rides, t, duration * 0.6, "sine.inOut");
}
/** Steps aside from what it pressed. */
export const leave = (t, [dx, dy] = [38, 30], part = null) => move([holder.pointer.end.x + dx, holder.pointer.end.y + dy], t, 0.35, part);
/** Hover, then press what is under the pointer in `name`, `t` being the moment it gives way. */
export function press(name, t, hover = 0.2) {
  cue("press", t, { name });
  const { x, y } = holder.pointer.end;
  const targets = frames[name].docs.map(({ doc }) => doc.elementsFromPoint(x, y).map((el) => el.closest("button, a, label, li, input")).find(Boolean)).filter(Boolean);
  for (const [flag, from] of [["data-is-hover", t - hover], ["data-is-active", t]]) {
    const on = live(0, (v) => {
      for (const target of targets) for (let el = target; el; el = el.parentElement) el.toggleAttribute(flag, v > 0.5);
    });
    tl.set(on, { v: 1 }, from);
    tl.set(on, { v: 0 }, t + 0.5);
  }
  holder.pointer.to({ dip: 1 }, t - 0.09, 0.1, "power2.out").to({ dip: 0 }, t + 0.08, 0.25, "power2.out");
  tl.fromTo($("i", holder.hand), { scale: 0.3, opacity: 0.5 }, { scale: 1.25, opacity: 0, duration: 0.45, ease: "power2.out" }, t);
}
/** Types what was typed there, with a person's rhythm and a caret, and ends at `t + duration`.
 * The state `name` comes with the first key. */
export function type(name, text, t, duration, query = "textarea") {
  const fields = each(name, query);
  const steps = keystrokes(text);
  const random = seeded(steps.length * 7919);
  const ends = [];
  let sum = 0;
  for (const [i, step] of steps.entries()) ends.push((sum += (0.55 + random() * 0.9) * (/[ .?,]$/.test(steps[i - 1] ?? "") ? 2.1 : 1) * (step.length === steps[i - 1]?.length ? 0.8 : 1)));
  cue("type", t, { name, duration, keys: ends.map((end) => t + (end / sum) * duration), spaces: steps.map((step) => step.endsWith(" ")) });
  const page = fields[0].ownerDocument;
  const { paddingLeft, paddingTop, lineHeight, font, letterSpacing, color } = page.defaultView.getComputedStyle(fields[0]);
  const ruler = page.createElement("span");
  ruler.style.cssText = `position:fixed;visibility:hidden;white-space:pre;font:${font};letter-spacing:${letterSpacing}`;
  page.body.append(ruler);
  const widths = steps.map((step) => {
    ruler.textContent = step;
    return ruler.getBoundingClientRect().width;
  });
  ruler.remove();
  const box = fields[0].getBoundingClientRect();
  // On its first line: a field for one line has it in the middle, a text area at the top.
  const line = fields[0].tagName === "TEXTAREA" ? Number.parseFloat(paddingTop) + Number.parseFloat(lineHeight) / 2 : box.height / 2;
  const carets = fields.map((field) => {
    const caret = field.ownerDocument.createElement("i");
    caret.style.cssText = `position:fixed;z-index:99;width:1.5px;height:19px;background:${color};left:${box.x + Number.parseFloat(paddingLeft)}px;top:${box.y + line - 9.5}px`;
    field.parentElement.append(caret); // in the part of the page that is shown when it is off it
    return caret;
  });
  const typed = live(1, (v) => {
    const count = ends.filter((end) => end <= v * sum + 1e-6).length;
    for (const field of fields) field.value = steps[count - 1] ?? "";
    for (const caret of carets) caret.style.transform = `translateX(${count ? widths[count - 1] + 0.5 : 0}px)`;
  });
  show(name, t + (ends[0] / sum) * duration);
  tl.fromTo(typed, { v: 0 }, { v: 1, duration, ease: "none", immediateRender: true }, t);
}
const said = (doc) => [...doc.querySelectorAll("ol.content-in > li:last-child > div .select-text")].at(-1);
/** The answer arrives as it does in the app: more text at every step, the rest follows below. */
export function stream(name, t, duration) {
  const before = (was && said(frames[was].docs[0].doc)?.textContent) || "";
  const writers = frames[name].docs.map(({ doc: page }) => {
    const answer = said(page);
    const walk = page.createTreeWalker(answer, 4);
    const texts = [];
    while (walk.nextNode()) if (walk.currentNode.data.trim()) texts.push([walk.currentNode, walk.currentNode.data]);
    const blocks = [...answer.querySelectorAll("p, ul, ol, li, br")];
    const total = texts.reduce((sum, [, text]) => sum + text.length, 0);
    const kept = answer.textContent.startsWith(before) ? before.length : 0;
    return (v) => {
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
    };
  });
  const written = live(1, (v) => writers.forEach((write) => write(v)));
  cue("stream", t, { name, duration });
  tl.fromTo(written, { v: 0 }, { v: 1, duration, ease: "none", immediateRender: true }, t);
}

// Words and the ribbon ---------------------------------------------------------------------------

const boards = {};
/** The words of a scene, standing in the space with their top left corner at `x, y, z`. */
export function board(id, { size = 44, ...pose }) {
  const el = $(`#${id}`);
  el.style.fontSize = `${size}px`;
  boards[id] = new Body(el, { ox: 0, oy: 0, o: 0, ...pose }, [el.offsetWidth, el.offsetHeight]);
  return boards[id];
}
/** Its lines stand up one after the other, from lying on the ground. */
export function raise(id, t, duration = 0.9, rows = ".row") {
  boards[id].pose.set({ o: 1 }, t);
  cue("raise", t, { id, duration });
  tl.fromTo(boards[id].el.querySelectorAll(rows), { rotationX: -88, opacity: 0 }, { rotationX: 0, opacity: 1, duration, ease: "expo.out", stagger: 0.09, immediateRender: true }, t);
}
export const words = (id) => boards[id];
/** The answer that comes here took longer in real life. */
export const note = (t, duration) => tl.fromTo("#note", { opacity: 0 }, { opacity: 1, duration: 0.3, ease: "none", immediateRender: true }, t).to("#note", { opacity: 0, duration: 0.3, ease: "none" }, t + duration);
export const drop = (id, t) => boards[id].pose.set({ o: 0 }, t);

const FROM = 8;
const across = (hour) => `${((hour - FROM) / (24 - FROM)) * 100}%`;
const EVENTS = [[10.5, 11.75], [14, 15], [19.5, 21]];
const DUES = { agenda: 13, laptop: 23, graph: 23.5 };
export const clock = live(FROM, (hour) => {
  const minutes = Math.round(hour * 60);
  const time = [Math.floor(minutes / 60), minutes % 60].map((n) => String(n).padStart(2, "0")).join(":");
  for (const now of document.querySelectorAll(".now")) {
    now.style.left = across(hour);
    now.firstChild.textContent = time;
  }
  for (const bar of document.querySelectorAll(".bar")) bar.classList.toggle("past", Number(bar.dataset.end) <= hour);
});
/** The same day as in the app: events as bars, due times as rings. It is as wide as the app's
 * and stands with its line at `x, y, z`. */
export function ribbon(width, pose) {
  const bars = EVENTS.map(([from, to]) => `<i class="bar" data-end="${to}" style="left:${across(from)};width:${((to - from) / (24 - FROM)) * 100}%"></i>`);
  const rings = Object.entries(DUES).map(([id, at]) => `<i class="dot ${id}-due" style="left:${across(at)}"></i>`);
  const hours = [8, 12, 16, 20, 24].map((hour) => `<div class="hour" style="left:${across(hour)}"><span>${hour}</span></div>`);
  const day = $("#day");
  day.style.width = `${width}px`;
  day.innerHTML = `<i class="track"></i>${bars.join("")}${rings.join("")}${hours.join("")}<i class="now"><span></span></i>`;
  gsap.set(".hour span", { xPercent: (i) => [0, -50, -50, -50, -100][i] });
  clock.v = FROM;
  boards.day = new Body(day, { ox: 0, oy: 0, ...pose }, [width, 1]);
  return boards.day;
}
/** The time of day travels to its hour. */
export function hour(to, t, duration = 1) {
  tl.to(clock, { v: to, duration, ease: "power2.inOut" }, t);
  cue("hour", t, { to, duration });
}
/** Night falls over the whole space (1), or day breaks (0). */
export function night(to, t, duration = 1) {
  dusk.to({ v: to }, t, duration, "sine.inOut");
  cue("night", t, { to, duration });
}
/** A due time on the ribbon is done, as the app shows it. */
export function finish(id, t) {
  cue("finish", t, { id });
  const done = live(0, (v) => $(`.${id}-due`).classList.toggle("past", v > 0.5));
  tl.set(done, { v: 1 }, t);
}

// From one window to the next --------------------------------------------------------------------

/** The window opens like a page out of a line, `width` long, that starts at `x, y` on its page: it
 * starts edge on to the eye and as wide as the line. */
export function unfold(window, { x, y, width }, t, duration = 1) {
  cue("unfold", t, { duration });
  const { pose } = slabs[window];
  const { eye } = view(t);
  const rx = (Math.atan2(eye.z - pose.end.z, eye.y - y - pose.end.y) * 180) / Math.PI;
  const s = width / W;
  place(window, { ox: x / (1 - s), oy: y, rx, s, o: 0 });
  // Not before it stands clear of what is in front of the line.
  pose.to({ o: 1 }, t + duration * 0.14, duration * 0.12, "none").to({ s: 1 }, t, duration * 0.62, "glide").to({ rx: 0 }, t, duration, "glide");
}
/** The other way round: the window closes into a line of its page. Move the camera first. */
export function fold(window, { x, y, width }, t, duration = 1) {
  cue("fold", t, { duration });
  const { pose } = slabs[window];
  const { eye } = view(t + duration);
  const rx = (Math.atan2(eye.z - pose.end.z, eye.y - y - pose.end.y) * 180) / Math.PI;
  const s = width / W;
  pose.set({ ox: x / (1 - s), oy: y, oz: 0 }, t).to({ rx }, t, duration, "glide").to({ s }, t + duration * 0.38, duration * 0.62, "glide");
  pose.to({ o: 0 }, t + duration * 0.58, duration * 0.2, "none");
  remove(window, t + duration);
}
/** The window `to` is hinged to the right edge of `from`, folded behind it, and swings out beside it. */
export function hinge(from, to, t, duration = 0.95) {
  cue("hinge", t, { duration });
  place(to, by(from, { x: W, ox: 0, oz: -THICK, ry: 180 }));
  turn(to, { ry: 0 }, t, duration, "swing");
}
/** The window turns over: the state `to`, of another window, is on its back. */
export function flip(from, to, t, duration = 1.1, way = -1) {
  cue("flip", t, { duration, way });
  const [front, back] = [slabs[from].pose, frames[to].slab.pose];
  place(frames[to].slab.name, by(from));
  front.set({ oz: -THICK }, t).to({ ry: front.end.ry + 180 * way }, t, duration, "swing");
  const rest = back.end.ry;
  back.set({ oz: -THICK, ry: rest - 180 * way }, t).to({ ry: rest }, t, duration, "swing");
  show(to, t);
  remove(from, t + duration);
}
gsap.registerEase("swing", bezier(0.55, 0, 0.2, 1));
/** The window is one face of a box, and it turns to the next: the state `to`, of another window. */
export function box(from, to, t, duration = 0.95, way = -1) {
  cue("box", t, { duration, way });
  const [front, side] = [slabs[from].pose, frames[to].slab.pose];
  place(frames[to].slab.name, by(from));
  const oz = -W / 2;
  front.set({ oz }, t).to({ ry: 90 * way }, t, duration, "swing");
  side.set({ oz, ry: -90 * way }, t).to({ ry: 0 }, t, duration, "swing");
  show(to, t);
  remove(from, t + duration);
}
/** The part at the right of a window shuts like a door on its inner edge. Under it is the state
 * `to` of another window, and on its back the other half of that, which the window `leaf` shows. */
export function shut(from, part, to, leaf, t, duration = 1.1) {
  cue("shut", t, { duration });
  const { slab } = frames[to];
  const { left, width } = slabs[from].parts[part].docs[slabs[from].shows.at(-1).name].rect;
  place(slab.name, by(from));
  place(leaf, by(from));
  const { z } = slab.pose.end;
  slabs[from].crops.push({ t, from: 0, to: left });
  slab.crops.push({ t, from: left, to: W, cast: false }, { t: t + duration });
  slabs[leaf].crops.push({ t, from: 0, to: left, cast: false });
  lift(from, part, { hx: -width / 2 }, t, 0);
  lift(from, part, { ry: -180 }, t, duration, "sine.inOut");
  slabs[leaf].pose.set({ ox: left, oz: -THICK, ry: 180, z: z + THICK }, t).to({ ry: 0, z: z + 1 }, t, duration, "sine.inOut");
  slab.pose.set({ dim: 0.3 }, t).to({ dim: 0 }, t, duration, "sine.inOut"); // the light comes in with the door
  show(to, t);
  slabs[leaf].shows.push({ name: to, t });
  for (const window of [from, leaf]) remove(window, t + duration);
}
/** The window falls forward over its foot, and the one behind it, `offset` from it, comes into the
 * light with its state `to`. */
export function tip(from, to, offset, t, duration = 0.9) {
  cue("tip", t, { duration });
  const { slab } = frames[to];
  place(slab.name, by(from, offset));
  slabs[from].pose.set({ oy: H, oz: -THICK }, t).to({ rx: -98 }, t, duration, "fall");
  slab.pose.set({ dim: 0.3 }, t).to({ dim: 0 }, t + duration * 0.3, duration * 0.7, "sine.inOut");
  show(to, t);
  remove(from, t + duration);
}
gsap.registerEase("fall", bezier(0.55, 0, 0.85, 0.5));
/** A part turns over about its long axis. On its back is the part `back` of the state `to` of the same
 * window, which goes to its own place in that page while the page changes behind it. */
export function over(window, part, to, back, t, duration = 0.8) {
  cue("over", t, { duration });
  const { parts, shows } = slabs[window];
  const [one, other] = [parts[part].docs[shows.at(-1).name].rect, parts[back].docs[to].rect];
  const { x, y, z } = parts[part].pose.end;
  const half = duration / 2;
  lift(window, part, { rx: 90 }, t, half, "power2.in");
  lift(window, back, { x: x + one.x + (one.width - other.width) / 2 - other.x, y: y + one.y + (one.height - other.height) / 2 - other.y, z, rx: -90 }, t + half, 0);
  lift(window, back, { rx: 0 }, t + half, half * 1.5, "back.out(1.2)");
  lift(window, back, { x: 0, y: 0 }, t + half, half * 2, "glide");
  show(to, t + half);
}
/** A pressed entry gives way, and the camera goes after it: `part` drops through the window to
 * its place in the window `to`, which stands right behind, and the hole it leaves opens. */
export function dive(from, part, rim, to, t, duration, look) {
  cue("dive", t, { duration });
  const { left, top, right, bottom } = slabs[from].parts[part].docs[slabs[from].shows.at(-1).name].rect;
  const [x, y] = [(left + right) / 2, (top + bottom) / 2];
  const z = slabs[to].pose.end.z - slabs[from].pose.end.z;
  slabs[from].hole = { t, part: rim, free: part, box: [left, top, right, bottom, 8], wide: [x - 250, y - 145, x + 250, y + 145, 24] };
  lift(from, part, { z: rim ? slabs[from].parts[rim].pose.end.z : 0 }, t, 0);
  lift(from, part, { z }, t, duration * 0.8, "power2.inOut");
  lift(from, part, { o: 0 }, t + duration * 0.15, duration * 0.2, "none"); // before what is behind it can be read
  cam(to, look, t, duration, "dive", "fly");
  remove(from, t + duration);
}
gsap.registerEase("dive", bezier(0.52, 0, 0.3, 1));
/** Into a screen: what the part `part` of the window `from` shows in its `glass` is really there,
 * far behind it. The window `to` is put where its own `picture` is seen exactly where the
 * screen has its `image`, and the camera flies through the middle of the glass, so that the
 * frame round it leaves the picture on all sides at once. */
export function through(from, part, { glass, image }, to, { state, picture }, t, duration, k) {
  cue("through", t, { duration });
  const outer = slabs[from];
  const large = spot(state, picture).at;
  const { x, y, z } = outer.parts[part].pose.at(t);
  const m = large.width / image.width;
  // Grown from the eye by `m`, the screen's picture is as large as the window's own, `m` times as far.
  const { eye } = view(t);
  const corner = outer.matrix(t).transformPoint({ x: image.left + x, y: image.top + y, z });
  const { rx, ry } = outer.pose.at(t);
  const back = new DOMMatrix().rotateAxisAngleSelf(1, 0, 0, rx).rotateAxisAngleSelf(0, 1, 0, ry).transformPoint({ x: large.left, y: large.top });
  const at = (axis) => eye[axis] + (corner[axis] - eye[axis]) * m - back[axis];
  place(to, { x: at("x"), y: at("y"), z: at("z"), rx, ry, ox: 0, oy: 0 });
  outer.hole = { t, part, box: [glass.left + x, glass.top + y, glass.right + x, glass.bottom + y, 7, 0.01] };
  show(state, t);
  // Straight on through the middle, it meets the window `m` times as far.
  const middle = outer.matrix(t).transformPoint({ x: (glass.left + glass.right) / 2 + x, y: (glass.top + glass.bottom) / 2 + y, z });
  const [dx, dy, dz] = ["x", "y", "z"].map((axis) => eye[axis] - middle[axis]);
  const goal = { x: eye.x - dx * m - at("x"), y: eye.y - dy * m - at("y"), z: eye.z - dz * m - at("z") };
  const angle = { ry: (-Math.atan2(dx, dz) * 180) / Math.PI, rx: (Math.asin(dy / Math.hypot(dx, dy, dz)) * 180) / Math.PI };
  for (const key in angle) angle[key] -= sway(t)[key]; // which goes on meanwhile
  cam(to, { ...goal, ...angle, k }, t, duration, "dive", "fly");
  remove(from, t + duration);
}

/** Closes the film at `t`. */
export function end(t) {
  cue("end", t);
  tl.set({}, {}, t);
  // Some 5 MB for each iframe: there is none that is never seen.
  for (const slab of Object.values(slabs))
    for (const [part, { docs }] of Object.entries(slab.parts))
      for (const name in docs) if (!slab.lifts(part, name)) throw new Error(`${slab.name}: ${part} never rises in ${name}, leave it out of "in"`);
}
