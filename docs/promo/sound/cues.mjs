// Asks the film when there is something to hear, and writes it to cues.<lang>.json.
// Usage: cd docs/promo && bun --install=force sound/cues.mjs ko|en   (one browser, for some seconds)
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright-core";

const [lang = "ko"] = process.argv.slice(2);
const RATE = 60; // how often a second the speed of the picture is taken
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  await page.goto(`${pathToFileURL(join(import.meta.dir, `../argos-intro.${lang}.html`)).href}#p0`);
  await page.waitForFunction(() => !!window.__argosCues, null, { polling: 100, timeout: 90_000 });
  const film = await page.evaluate((rate) => {
    const tl = window.__argosTimeline;
    const cues = window.__argosCues.toSorted((a, b) => a.t - b.t);
    // Where in the frame a press is, from its left edge (0) to its right one (1).
    for (const one of cues.filter(({ kind }) => kind === "press")) {
      tl.time(one.t);
      const hand = [...document.querySelectorAll(".hand")].find((el) => getComputedStyle(el).visibility === "visible").getBoundingClientRect();
      one.x = Math.min(1, Math.max(0, (hand.x - document.querySelector("#vp").getBoundingClientRect().x) / document.querySelector("#vp").clientWidth));
    }
    const duration = tl.duration();
    const speed = Array.from({ length: Math.floor(duration * rate) }, (_, i) => Math.round(window.__argosMotion(i / rate, (i + 1) / rate) * 10) / 10);
    return { duration, rate, cues, speed };
  }, RATE);
  const kinds = Object.groupBy(film.cues, ({ kind }) => kind);
  if (!["scene", "press", "type", "show", "lift", "end"].every((kind) => kinds[kind])) throw new Error(`cues are missing: ${Object.keys(kinds)}`);
  writeFileSync(join(import.meta.dir, `cues.${lang}.json`), JSON.stringify(film, (_, value) => (typeof value === "number" ? Math.round(value * 1e4) / 1e4 : value)));
  console.log(`${lang}: ${film.duration.toFixed(2)} s, ${Object.entries(kinds).map(([kind, all]) => `${kind} ${all.length}`).join(", ")}`);
} finally {
  await browser.close();
}
