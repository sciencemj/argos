// Builds the film page from the shot app (stage/out/<lang>.json), the scenes and the words.
// Usage: cd docs/promo/film && bun build.mjs ko|en
// Writes ../argos-intro.<lang>.html: one file, but for GSAP and the fonts from their CDNs.
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { keystrokes } from "./keys.js";
import { TEXTS } from "./texts.mjs";

const here = import.meta.dir;
const [lang = "ko"] = process.argv.slice(2);
const words = TEXTS[lang];
if (!words) throw new Error("usage: build.mjs ko|en");
const read = (path) => readFileSync(join(here, path), "utf8");
const shot = JSON.parse(read(`../stage/out/${lang}.json`));

// Only the states the scenes name, in the order they were shot: later ones lie on top.
const scenes = readdirSync(here).filter((file) => file.endsWith(".js")).map(read).join("\n");
const order = shot.order.filter((name) => scenes.includes(`"${name}"`));
const states = {};
const assets = {};
// The agent's page in the film is the sharp picture taken at the same moment as the app's own.
const sharp = new Map(
  shot.browser.map(({ frame, sharp: better }) => [shot.assets[frame.slice(6)], shot.assets[better.slice(6)]]),
);
for (const name of order) {
  const { width, height, then = [] } = shot.states[name];
  // A folder of the stage, on a part of the page the film never shows: the file is public.
  const html = shot.states[name].html.replace(/(\/private)?\/tmp\/argos-\w+/g, "~");
  states[name] = { html, width, height, then };
  for (const { type } of then) if (type && keystrokes(type).at(-1) !== type) throw new Error(`cannot type: ${type}`);
  for (const [, id] of html.matchAll(/asset:([0-9a-f]{12})/g)) assets[id] = sharp.get(shot.assets[id]) ?? shot.assets[id];
}
// Each state gets only the font files it has letters of (`faces`, by number). The whole list is
// 250 KB of rules, and some 200 iframes with it took 2 GB of memory.
const faces = [];
for (const href of shot.fonts) {
  // Google Fonts answers an unknown browser with older, whole fonts.
  const answer = await fetch(href, { headers: { "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36" } });
  if (!answer.ok) throw new Error(`${href}: ${answer.status}`);
  faces.push(...((await answer.text()).match(/@font-face\s*\{[^}]*\}/g) ?? []));
}
const ranges = faces.map((face) => [...face.matchAll(/U\+([0-9a-f]+)(?:-([0-9a-f]+))?/gi)].map(([, from, to = from]) => [from, to].map((hex) => Number.parseInt(hex, 16))));
if (!ranges.length || ranges.some((some) => !some.length)) throw new Error("the fonts do not come in ranges of letters");
const typed = Object.values(states).flatMap(({ then }) => then.flatMap(({ type }) => type ?? []));
for (const state of Object.values(states)) {
  // What is written there is typed there, key by key.
  const steps = typed.filter((text) => state.html.includes(text)).flatMap(keystrokes);
  const letters = [...new Set([state.html, ...steps].join(""))].map((letter) => letter.codePointAt(0));
  state.faces = [...faces.keys()].filter((i) => ranges[i].some(([from, to]) => letters.some((letter) => letter >= from && letter <= to)));
}
const packed = Bun.gzipSync(JSON.stringify({ css: shot.css, faces, assets, states }), { level: 9 });

const bundle = await Bun.build({ entrypoints: [join(here, "scenes.js")], target: "browser", format: "iife", minify: true });
if (!bundle.success) throw new AggregateError(bundle.logs, "the scenes do not build");
const js = (await bundle.outputs[0].text()).replaceAll("</script", "<\\/script");

const rich = (text) => text.replace(/\*(.+?)\*/g, "<b>$1</b>");
const rows = (text) => text.split("\n").map((line) => `<span class="row">${rich(line)}</span>`).join("");
const [, dog] = shot.states[order[0]].html.match(/viewBox="107 138 780 780"[^>]*><path[^>]* d="([^"]+)"/);
const brand = `<div class="row brand"><svg viewBox="107 138 780 780"><path fill-rule="evenodd" d="${dog}"/></svg><span>Argos</span></div>`;
const boards = Object.entries(words.boards)
  .map(([id, [title, line, foot]]) => `<div class="board" id="t-${id}">${["intro", "outro"].includes(id) ? brand : ""}${title ? `<h2>${rows(title)}</h2>` : ""}<p>${rows(line)}</p>${foot ? `<p class="foot">${rows(foot)}</p>` : ""}</div>`)
  .join("\n        ");
const slots = {
  ...words, lang, boards, js,
  css: read("film.css"),
  fonts: shot.fonts[0].replaceAll("&", "&amp;"),
  shot: Buffer.from(packed).toString("base64"),
};
const out = join(here, `../argos-intro.${lang}.html`);
const page = read("film.html").replace(/\{\{(\w+)\}\}/g, (_, slot) => {
  if (slots[slot] === undefined) throw new Error(`nothing for {{${slot}}}`);
  return slots[slot];
});
writeFileSync(out, page);
console.log(`${out}: ${order.length} states, ${(page.length / 1e6).toFixed(2)} MB`);
