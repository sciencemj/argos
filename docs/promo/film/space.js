// The film's space: a camera, the app's windows as slabs, parts of a window that rise off it,
// boards of words, and the holes the camera flies through. Every pose is a function of the
// film's time (`Track`) and `paint` writes all of them, so a jump to any time is right.
// One unit is one pixel of the app; the camera's `k` is how many pixels of the frame that makes.
const { gsap } = window;
const LENS = 2400; // the camera's distance from what it sees one to one, in pixels of the frame
export const [W, H] = [1200, 640];
export const THICK = 12;
const EDGES = 8; // layers that make a slab's side
const LEAD = 0.12; // seconds an iframe is drawn unseen before it is needed: its first picture comes late
const HOVER = 12; // the pointer's height over what it points at

// Values over time -------------------------------------------------------------------------------

const blend = (value, target, e) => {
  for (const key in target) value[key] = e === 1 ? target[key] : value[key] + (target[key] - value[key]) * e;
};
/** A set of numbers over the film's time: a rest, and moves that each lead from whatever the
 * ones before are doing at that moment, so moves may overlap without a jump. Write the moves of
 * one number in the order of their times. */
export class Track {
  constructor(rest, mix = blend) {
    Object.assign(this, { rest, mix, end: { ...rest }, moves: [] });
  }
  to(target, t, duration = 0.9, ease = "glide", how) {
    this.moves.push({ target, t, duration, ease: gsap.parseEase(ease), how });
    Object.assign(this.end, target);
    return this;
  }
  set(target, t) {
    return this.to(target, t, 0);
  }
  at(t) {
    const value = { ...this.rest };
    for (const one of this.moves)
      if (t >= one.t) this.mix(value, one.target, t < one.t + one.duration ? one.ease((t - one.t) / one.duration) : 1, one.how);
    return value;
  }
}

// Camera -----------------------------------------------------------------------------------------

const turned = (m, rx, ry) => m.rotateAxisAngleSelf(1, 0, 0, rx).rotateAxisAngleSelf(0, 1, 0, ry);
/** From what the camera looks at to where it stands. */
const arm = ({ rx, ry, k }) =>
  new DOMMatrix().rotateAxisAngleSelf(0, 1, 0, -ry).rotateAxisAngleSelf(1, 0, 0, -rx).transformPoint({ z: LENS / k });
const camera = new Track({ x: 0, y: 0, z: 0, k: 1, rx: 0, ry: 0 }, (value, target, e, how) => {
  const { x, y, z, k } = value;
  const from = arm(value);
  const { k: to = k, ...rest } = target;
  blend(value, rest, e);
  value.k = k * (to / k) ** e;
  if (how === "fly") {
    // Its eye goes in a line: through what stands between here and there.
    const [there, now] = [arm({ ...value, ...target }), arm(value)];
    for (const [axis, start] of [["x", x], ["y", y], ["z", z]])
      value[axis] = (start + from[axis]) * (1 - e) + (target[axis] + there[axis]) * e - now[axis];
  } else {
    // What it goes to moves evenly over the frame, however much the scale changes meanwhile.
    const pan = to > k ? 1 - ((1 - e) * k) / value.k : (e * to) / value.k;
    value.x = x + ((target.x ?? x) - x) * pan;
    value.y = y + ((target.y ?? y) - y) * pan;
  }
});
/** The camera floats: never the same still twice. */
export const sway = (t) => ({ ry: 0.9 * Math.sin(t * 0.83), rx: 0.45 * Math.sin(t * 0.61 + 1.2) });
let seen = {};
export function view(t) {
  if (seen.t === t && seen.count === camera.moves.length) return seen;
  const pose = camera.at(t);
  const { rx, ry } = sway(t);
  pose.rx += rx;
  pose.ry += ry;
  const matrix = turned(new DOMMatrix().translateSelf(0, 0, LENS - LENS / pose.k), pose.rx, pose.ry).translateSelf(-pose.x, -pose.y, -pose.z);
  seen = { t, count: camera.moves.length, pose, matrix, eye: matrix.inverse().transformPoint({ z: LENS }) };
  return seen;
}
/** Moves the camera to look at a point of the window `on` (or of the space, for null). */
export function cam(on, to, t, duration = 0.9, ease = "glide", how) {
  const { x, y, z } = on ? slabs[on].pose.end : { x: 0, y: 0, z: 0 };
  camera.to({ ...to, x: to.x + x, y: to.y + y, z: (to.z ?? 0) + z }, t, duration, ease, how);
}

// Bodies -----------------------------------------------------------------------------------------

const put = (el, key, value) => {
  el.painted ??= {};
  if (el.painted[key] === value) return;
  el.painted[key] = value;
  el.style.setProperty(key, value);
};
const add = (parent, name, tag = "div") => parent.appendChild(Object.assign(document.createElement(tag), { className: name }));
const world = () => document.querySelector("#world");
const bodies = [];

/** Something flat that stands in the space, turning about the point `ox, oy, oz` of itself. */
export class Body {
  constructor(el, pose = {}, [width, height] = [W, H]) {
    Object.assign(this, { el, width, height });
    this.pose = new Track({ x: 0, y: 0, z: 0, rx: 0, ry: 0, ox: width / 2, oy: height / 2, oz: 0, s: 1, o: 1, ...pose });
    bodies.push(this);
  }
  matrix(t) {
    const { x, y, z, rx, ry, ox, oy, oz, s } = this.pose.at(t);
    return turned(new DOMMatrix().translateSelf(x + ox, y + oy, z + oz), rx, ry).scaleSelf(s, s, s).translateSelf(-ox, -oy, -oz);
  }
  visible(t) {
    return this.pose.at(t).o > 0;
  }
  paint(t) {
    const there = this.visible(t);
    put(this.el, "visibility", there ? "visible" : "hidden");
    if (!there) return;
    put(this.el, "transform", `${this.matrix(t)}`);
    put(this.el, "opacity", `${this.pose.at(t).o}`);
  }
}

export const slabs = {};
/** A window of the app: its states on the face, a side, a shadow in the air behind it. Its pose has
 * a `page` too, how much of the page is there behind what is off it (at 0 only the shadows are),
 * and a `dim`, how much light it lacks. */
export class Slab extends Body {
  constructor(name, pose, parts) {
    super(add(world(), "slab"), { page: 1, dim: 0, ...pose });
    slabs[name] = this;
    Object.assign(this, { name, states: {}, parts: {}, shows: [], hole: null, crops: [] });
    this.cast = world().insertBefore(add(world(), "cast"), this.el);
    this.edges = Array.from({ length: EDGES }, (_, i) => {
      const edge = add(this.el, "edge");
      edge.style.transform = `translateZ(${(-THICK * (EDGES - i)) / EDGES}px)`;
      return edge;
    });
    this.face = add(this.el, "face");
    this.under = add(this.face, "under");
    this.shade = add(this.face, "shade");
    for (const [part, { card = true, round = false, plate = false }] of Object.entries(parts)) {
      const el = add(this.el, `part${round ? " round" : ""}`);
      const shadows = card ? [add(this.under, "near"), add(this.under, "far")] : [];
      // It turns about its middle, or about what lies `hx` to the right of there.
      const pose = new Track({ x: 0, y: 0, z: 0, rx: 0, ry: 0, hx: 0, s: 1, o: 1 });
      this.parts[part] = { el, shadows, room: plate === true ? 3 : plate, plate: plate && add(el, "plate"), tint: add(el, "tint"), pose, docs: {} };
    }
    this.hand = add(this.el, "hand");
    this.hand.innerHTML = '<i></i><svg viewBox="0 0 16 22"><path stroke-linejoin="round" d="M1 1v16l4.4-4 3 7 3.2-1.4-3-6.8H15z"/></svg>';
    this.trace = add(this.el, "trace"); // its shadow
    this.pointer = new Track({ x: 700, y: 420, o: 0, dip: 0 });
  }
  /** The state on the face at `t`, and the one it fades in over. */
  at(t) {
    let i = this.shows.findLastIndex((one) => one.t <= t);
    if (i < 0 || !this.shows[i].name) return null;
    const { name, t: from, fade } = this.shows[i];
    const share = fade ? Math.min(1, (t - from) / fade) : 1;
    return { name, share, before: share < 1 ? this.shows[--i]?.name : null };
  }
  visible(t) {
    const hole = this.hole && t >= this.hole.t;
    return Boolean(this.at(t)) && !(hole && this.eye(t).z <= this.level(t) + 4);
  }
  eye(t) {
    return this.matrix(t).inverse().transformPoint(view(t).eye);
  }
  level(t) {
    return this.hole.part ? this.parts[this.hole.part].pose.at(t).z : 0;
  }
  /** The hole as it must be cut at the height `z` so that nothing behind its rim shows. */
  cut(t, z, eye) {
    const { box, wide, t: from } = this.hole;
    if (t < from) return "none";
    const level = this.level(t);
    // It opens as the eye comes near, so that its rim leaves the frame before the camera is there.
    const start = this.eye(from).z - this.level(from);
    const g = wide ? Math.min(1, Math.max(0, (start - (eye.z - level)) / (start - 480))) ** 1.4 : 0;
    const reach = (eye.z - z) / (eye.z - level);
    const slack = z < level ? 4 : 0; // what lies deeper keeps out of sight behind the rim
    const [left, top, right, bottom, r, foot = r] = box.map((side, i) => side + ((wide ?? box)[i] - side) * g);
    const [l, rr] = [left - slack, right + slack].map((v) => eye.x + (v - eye.x) * reach);
    const [u, d] = [top - slack, bottom + slack].map((v) => eye.y + (v - eye.y) * reach);
    const [c, e] = [r, foot].map((one) => Math.min(one * reach, (rr - l) / 2, (d - u) / 2));
    const n = (v) => v.toFixed(2);
    const arc = (size, x, y) => `a${n(size)} ${n(size)} 0 0 1 ${n(x * size)} ${n(y * size)}`;
    return `path(evenodd, "M-200 -200H1400V840H-200Z M${n(l + c)} ${n(u)}H${n(rr - c)}${arc(c, 1, 1)}V${n(d - e)}${arc(e, -1, 1)}H${n(l + e)}${arc(e, -1, -1)}V${n(u + c)}${arc(c, 1, -1)}Z")`;
  }
  /** The strip of the window that is there, as `{ from, to, cast }` from its left edge: all of it for null. */
  crop(t) {
    return this.crops.findLast((one) => one.t <= t);
  }
  /** Where a part is, as it is shown by `copy`. */
  partMatrix(part, { rect: { left, top, width, height } }, t) {
    const { x, y, z, rx, ry, hx, s } = this.parts[part].pose.at(t);
    const [cx, cy] = [left + width / 2 + hx, top + height / 2];
    const up = z < 0 ? z : Math.max(1, z); // nearer than that, Chromium may draw the page over it
    return turned(new DOMMatrix().translateSelf(cx + x, cy + y, up), rx, ry).scaleSelf(s, s, 1).translateSelf(-cx, -cy);
  }
  /** Whether a part is away from its place on the page. */
  off(part, t) {
    const { x, y, z, rx, ry, s, o } = this.parts[part].pose.at(t);
    return Boolean(x || y || z || rx || ry || s !== 1 || o !== 1);
  }
  /** Whether a part is ever off its page while the state `name` is there. */
  lifts(part, name) {
    return this.shows.some(({ name: shown, t }, i) => {
      if (shown !== name) return false;
      const until = this.shows[i + 1]?.t ?? Number.POSITIVE_INFINITY;
      const moves = this.parts[part].pose.moves.filter((move) => move.t < until && move.t + move.duration > t);
      return [t, ...moves.map((move) => (Math.max(t, move.t) + Math.min(until, move.t + move.duration)) / 2)].some((at) => this.off(part, at));
    });
  }
  /** The iframes that are seen at `t`: the state on the face, and the copies of what is off it. */
  frames(t) {
    const shown = this.visible(t) ? this.at(t) : null;
    if (!shown) return new Set();
    const [page, ...copies] = this.states[shown.name];
    return new Set([page, this.states[shown.before]?.[0], ...copies.filter(({ part }) => this.off(part, t))].map((one) => one?.frame));
  }
  paint(t) {
    const [soon, now] = [this.frames(t + LEAD), this.frames(t)];
    const shown = this.visible(t) ? this.at(t) : null;
    put(this.el, "visibility", shown ? "visible" : "hidden");
    put(this.cast, "visibility", shown ? "visible" : "hidden");
    const pose = this.pose.at(t);
    for (const [name, state] of Object.entries(this.states)) {
      for (const { frame, part } of state) {
        put(frame, "visibility", now.has(frame) || soon.has(frame) ? "visible" : "hidden");
        put(frame, "opacity", now.has(frame) ? `${part ? 1 : pose.page}` : "0.001");
      }
      if (name === shown?.name) put(state[0].frame, "opacity", `${shown.share * pose.page}`);
      put(state[0].frame, "z-index", name === shown?.name ? "2" : "1");
    }
    if (!shown) return;
    const { pose: look } = view(t);
    const eye = this.hole ? this.eye(t) : null;
    put(this.el, "transform", `${this.matrix(t)}`);
    const facing = Math.cos(((look.ry + pose.ry) * Math.PI) / 180) * Math.cos(((look.rx + pose.rx) * Math.PI) / 180);
    // The page may be gone while its parts are there. Not on the whole, which that would flatten.
    for (const el of [this.face, ...this.edges]) put(el, "opacity", `${pose.o * (el === this.face ? 1 : pose.page ** 6)}`);
    put(this.face, "--there", `${pose.page * 100}%`);
    put(this.shade, "opacity", (pose.page * Math.max(0, pose.dim + 0.15 * (1 - facing) + 0.05 * Math.sin((pose.ry * Math.PI) / 180))).toFixed(4));
    const crop = this.crop(t);
    if (this.crops.length) for (const el of [this.face, ...this.edges]) put(el, "clip-path", crop?.to ? `inset(0 ${W - crop.to}px 0 ${crop.from}px)` : "none");
    if (this.hole) {
      const base = this.cut(t, 0, eye);
      for (const el of [this.face, ...this.edges]) put(el, "clip-path", base);
    }
    // It falls on nothing in particular, behind all of the window, and goes as the window turns away.
    const corners = [[0, 0], [W, 0], [0, H], [W, H]].map(([x, y]) => this.matrix(t).transformPoint({ x, y }));
    const [lean, flat] = [pose.ry, pose.rx].map((angle) => Math.abs(Math.cos((angle * Math.PI) / 180)));
    const mean = (axis) => corners.reduce((sum, corner) => sum + corner[axis], 0) / 4;
    const far = [mean("x"), mean("y") + 70, Math.min(...corners.map(({ z }) => z)) - 160].map((v) => `${v * 10}px`); // it is drawn at a tenth of the size
    put(this.cast, "transform", `translate3d(${far}) scale(${10 * lean},${10 * flat})`);
    put(this.cast, "opacity", (this.hole && t >= this.hole.t) || crop?.cast === false ? "0" : (pose.o * pose.page * lean ** 4 * flat ** 4).toFixed(3));
    // A part that is off the page is shown by its own copy; everywhere else there is a gap.
    const docs = this.states[shown.name];
    const heights = {};
    for (const [name, part] of Object.entries(this.parts)) {
      const { x, y, z, rx, ry, o } = part.pose.at(t);
      const copy = part.docs[shown.name];
      const off = Boolean(copy) && this.off(name, t);
      heights[name] = z;
      for (const other of copy ? docs : []) {
        const el = other === copy ? null : other.marks[name];
        if (el) el.style.setProperty("visibility", off ? "hidden" : "", "important");
      }
      for (const el of [...part.shadows, part.plate, part.tint]) if (el) put(el, "visibility", off ? "inherit" : "hidden");
      if (!off) continue;
      const { left, top, width, height } = copy.rect;
      const [lean, flat] = [ry, rx].map((angle) => Math.abs(Math.cos((angle * Math.PI) / 180)));
      const ground = part.plate ? Math.min(1, Math.max(0, z / 16)) : 1; // what keeps its shadow out of sight
      // A row has no ground of its own: a card comes up under it, `room` longer than the row.
      const edge = part.plate ? { left: left - 16, top: top - 4, width: width + 32, height: height + 4 + part.room } : { left, top, width, height };
      for (const el of [part.plate, part.tint]) if (el) for (const [key, value] of Object.entries(edge)) put(el, key, `${value}px`);
      if (part.plate) put(part.plate, "opacity", `${ground}`);
      put(part.tint, "border-radius", part.plate ? "12px" : copy.radius);
      put(part.tint, "opacity", (0.28 * (1 - lean * flat)).toFixed(4)); // it loses the light as it turns
      put(part.el, "transform", `${this.partMatrix(name, copy, t)}`);
      put(part.el, "opacity", `${o * pose.o}`);
      if (this.hole) put(part.el, "clip-path", name === this.hole.free ? "none" : this.cut(t, z, eye));
      for (const [i, el] of part.shadows.entries()) {
        const height3 = Math.max(0, z);
        const soft = Math.min(i ? 44 : 10, height / 2.2); // a solid middle, and the blur around it
        const place = { left: left + x + soft, top: top + y + soft, width: width - 2 * soft, height: height - 2 * soft, "--soft": soft };
        for (const [key, value] of Object.entries(place)) put(el, key, `${value}px`);
        put(el, "transform", `${i ? `translate(${z * 0.12}px,${z * 0.4}px) scale(${1 - z / 2400})` : `translate(${z * 0.03}px,${z * 0.1}px)`}${lean * flat < 1 ? ` scale(${lean},${flat})` : ""}`);
        put(el, "opacity", (o * ground ** 2 * (i ? Math.min(1, height3 / 70, (soft * 2.8) / height3) : Math.min(1, height3 / 8) * Math.exp(-height3 / 60))).toFixed(3));
      }
    }
    const { x, y, o, dip, ...rides } = this.pointer.at(t);
    const ground = Object.entries(rides).reduce((sum, [part, share]) => sum + share * (heights[part] ?? 0), 0);
    const height = 2 + HOVER * (1 - dip);
    put(this.hand, "opacity", `${o}`);
    put(this.trace, "opacity", `${o * 0.3}`);
    put(this.hand, "visibility", o ? "inherit" : "hidden");
    put(this.trace, "visibility", o ? "inherit" : "hidden");
    if (!o) return;
    this.tip = { x, y, z: ground + height };
    put(this.hand, "transform", `translate3d(${x}px,${y}px,${ground + height}px)`);
    put(this.trace, "transform", `translate3d(${x + height * 0.3}px,${y + height * 0.55}px,${ground + 1}px)`);
  }
}

/** How much of the night has fallen: film.css mixes its two palettes by it. */
export const dusk = new Track({ v: 0 });
/** Everything in its place at `t`. */
export function paint(t) {
  put(document.querySelector("#film"), "--night", dusk.at(t).v.toFixed(3));
  put(world(), "transform", `${view(t).matrix} scale3d(0.5,0.5,0.5)`);
  for (const body of bodies) body.paint(t);
}

/** How far what is in the frame moves in it between two times, in its pixels: for the renderer,
 * which blurs what is fast. */
export function motion(from, to) {
  const onto = (t, matrix, point) => {
    const { x, y, z } = view(t).matrix.multiply(matrix).transformPoint(point);
    const near = LENS - z;
    return near < 60 ? null : [(x * LENS) / near, (y * LENS) / near];
  };
  let most = 0;
  const check = (body, points) => {
    const [a, b] = [body.matrix(from), body.matrix(to)];
    for (const [p, q] of points) {
      const [before, after] = [onto(from, a, p), onto(to, b, q)];
      if (!before || !after || [before, after].every(([x, y]) => Math.abs(x) > 960 || Math.abs(y) > 540)) continue;
      most = Math.max(most, Math.hypot(after[0] - before[0], after[1] - before[1]));
    }
  };
  for (const body of bodies) {
    if (!body.visible(from) || !body.visible(to)) continue;
    const points = [];
    for (let i = 0; i <= 8; i++) for (let j = 0; j <= 4; j++) points.push({ x: (body.width * i) / 8, y: (body.height * j) / 4 });
    check(body, points.map((p) => [p, p]));
    if (!body.parts) continue;
    const hands = [from, to].map((t) => body.pointer.at(t));
    if (hands[0].o) check(body, [hands]);
    const shown = body.at(from).name;
    for (const [part, { docs }] of Object.entries(body.parts)) {
      if (!docs[shown]) continue;
      const { left, top, width, height } = docs[shown].rect;
      const [a, b] = [from, to].map((t) => body.partMatrix(part, docs[shown], t));
      const corners = [[0, 0], [1, 0], [0, 1], [1, 1], [0.5, 0.5]].map(([i, j]) => ({ x: left + i * width, y: top + j * height }));
      check(body, corners.map((p) => [a.transformPoint(p), b.transformPoint(p)]));
    }
  }
  return most;
}
