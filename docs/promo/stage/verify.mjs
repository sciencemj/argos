// Checks that the states shoot.mjs kept look like the app did: shows each one in an iframe
// without scripts, the way the film does, and compares it with the picture of the live page.
// Usage: cd docs/promo/stage && bun --install=force verify.mjs ko|en[.part] [state ...]
// Prints the pixels that differ. If one can see any of them, it exits with 1 and leaves
// out/<lang>/_copy/<state>.png and _diff/<state>.png. So does Hangul in an English state.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "playwright-core";
import { scroll, standalone } from "./page.mjs";

const OFF = 24; // of 255 in any channel: a difference one can see, not the smoothing of an edge

const [file = "ko", ...only] = process.argv.slice(2);
const out = join(import.meta.dir, "out");
const shot = JSON.parse(readFileSync(join(out, `${file}.json`), "utf8"));
const leftovers = ["_copy", "_diff"].map((folder) => join(out, shot.lang, folder));
for (const folder of leftovers) {
  rmSync(folder, { recursive: true, force: true });
  mkdirSync(folder);
}

/** In a page: how far apart two pictures are, and where (red). */
async function compare([a, b, off]) {
  const read = async (data) => {
    const image = new Image();
    image.src = `data:image/png;base64,${data}`;
    await image.decode();
    const canvas = new OffscreenCanvas(image.width, image.height);
    const at = canvas.getContext("2d", { willReadFrequently: true });
    at.drawImage(image, 0, 0);
    return at.getImageData(0, 0, image.width, image.height);
  };
  const [one, two] = [await read(a), await read(b)];
  if (one.width !== two.width || one.height !== two.height) return { share: 1, max: 255, exact: 0 };
  let seen = 0;
  let any = 0;
  let max = 0;
  const [x, y] = [[one.width, 0], [one.height, 0]];
  for (let i = 0; i < one.data.length; i += 4) {
    let far = 0;
    for (let c = 0; c < 4; c++) far = Math.max(far, Math.abs(one.data[i + c] - two.data[i + c]));
    if (far) any++;
    max = Math.max(max, far);
    if (far > off) {
      seen++;
      const [px, py] = [(i / 4) % one.width, Math.floor(i / 4 / one.width)];
      [x[0], x[1], y[0], y[1]] = [Math.min(x[0], px), Math.max(x[1], px), Math.min(y[0], py), Math.max(y[1], py)];
    }
    if (far > off) two.data.set([255, 0, 0, 255], i);
    else two.data[i + 3] /= 5; // the rest stays, faintly
  }
  const canvas = document.createElement("canvas");
  [canvas.width, canvas.height] = [one.width, one.height];
  canvas.getContext("2d").putImageData(two, 0, 0);
  const pixels = one.width * one.height;
  return { share: seen / pixels, any: any / pixels, max, where: seen ? [...x, ...y].map((v) => v / 2) : null, diff: canvas.toDataURL().split(",")[1] };
}

const browser = await chromium.launch();
const page = await browser.newPage({ deviceScaleFactor: 2 });
const table = await browser.newPage();
let bad = 0;
for (const name of only.length ? only : shot.order) {
  const state = shot.states[name];
  const hangul = shot.lang === "en" && state.html.match(/[^<>"]*[ㄱ-ㆎ가-힣][^<>"]*/);
  if (hangul) {
    console.log(`BAD ${name.padEnd(24)} not in English: ${hangul[0]}`);
    bad++;
  }
  await page.setViewportSize({ width: state.width, height: state.height });
  await page.setContent(
    `<!doctype html><style>html,body{margin:0;background:transparent}iframe{display:block;border:0;width:100vw;height:100vh}</style><iframe sandbox="allow-same-origin"></iframe>`,
  );
  const frame = page.locator("iframe");
  await frame.evaluate(
    (el, html) => new Promise((done) => {
      el.onload = done;
      el.srcdoc = html;
    }),
    standalone(shot, state),
  );
  await frame.evaluate((el) => el.contentDocument.fonts.ready.then(() => true));
  await frame.evaluate((el, code) => new Function(`return ${code}`)()(el.contentDocument), String(scroll));
  const copy = await page.screenshot({ omitBackground: true });
  const live = readFileSync(join(out, state.png));
  const { share, any, max, where, diff } = await table.evaluate(compare, [live.toString("base64"), copy.toString("base64"), OFF]);
  const ok = !share;
  console.log(
    `${ok ? "ok " : "BAD"} ${name.padEnd(24)} seen ${(share * 100).toFixed(4)}%  any ${(any * 100).toFixed(4)}%  max ${max}${where ? `  at x ${where[0]}-${where[1]}, y ${where[2]}-${where[3]}` : ""}`,
  );
  if (ok) continue;
  bad++;
  writeFileSync(join(leftovers[0], `${name}.png`), copy);
  if (diff) writeFileSync(join(leftovers[1], `${name}.png`), Buffer.from(diff, "base64"));
}
await browser.close();
console.log(bad ? `${bad} problems` : "every state looks like the app");
process.exit(bad ? 1 : 0);
