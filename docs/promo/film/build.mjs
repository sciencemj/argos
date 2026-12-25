// Builds the film page from the shot app (stage/out/<lang>.json), the scenes and the words.
// Usage: cd docs/promo/film && bun build.mjs ko|en
// Writes ../argos-intro.<lang>.html: one file, but for GSAP and the fonts from their CDNs.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { keystrokes } from "./keys.js";
import { ADDRESS, TEXTS } from "./texts.mjs";

const here = import.meta.dir;
const [lang = "ko"] = process.argv.slice(2);
const words = TEXTS[lang];
if (!words) throw new Error("usage: build.mjs ko|en");
const read = (path) => readFileSync(join(here, path), "utf8");
const shot = JSON.parse(read(`../stage/out/${lang}.json`));

// Only the states the scenes name, in the order they were shot: later ones lie on top.
const scenes = read("scenes.js");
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
const packed = Bun.gzipSync(JSON.stringify({ css: shot.css, fonts: shot.fonts, assets, order, states }), { level: 9 });

const bundle = await Bun.build({ entrypoints: [join(here, "scenes.js")], target: "browser", format: "iife", minify: true });
if (!bundle.success) throw new AggregateError(bundle.logs, "the scenes do not build");
const js = (await bundle.outputs[0].text()).replaceAll("</script", "<\\/script");

const rich = (text) => text.replace(/\*(.+?)\*/g, "<b>$1</b>");
const rows = (lines) => lines.map((line) => `<div class="row"><span>${rich(line)}</span></div>`).join("");
const heads = Object.entries(words.scenes)
  .map(([id, [title, line, need]]) => {
    const h2 = title ? `<span>${rich(title)}</span>` : "&nbsp;";
    return `<div class="head" id="head-${id}"><h2>${h2}</h2><p><span>${line}${need ? `<em>${need}</em>` : ""}<em class="note">${words.note}</em></span></p></div>`;
  })
  .join("\n      ");
const [, dog] = shot.states[order[0]].html.match(/viewBox="107 138 780 780"[^>]*><path[^>]* d="([^"]+)"/);
const slots = {
  ...words, lang, heads, dog, js,
  address: ADDRESS,
  css: read("film.css"),
  fonts: shot.fonts[0].replaceAll("&", "&amp;"),
  intro: rows(words.intro),
  outro: rows(words.outro),
  shot: Buffer.from(packed).toString("base64"),
};
const out = join(here, `../argos-intro.${lang}.html`);
const page = read("film.html").replace(/\{\{(\w+)\}\}/g, (_, slot) => {
  if (slots[slot] === undefined) throw new Error(`nothing for {{${slot}}}`);
  return slots[slot];
});
writeFileSync(out, page);
console.log(`${out}: ${order.length} states, ${(page.length / 1e6).toFixed(2)} MB`);
