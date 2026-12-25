// Renders a promo page to mp4 frame by frame (deterministic, independent of machine speed):
// several browsers each draw a run of frames, and one encoder takes them all, so no seam.
// Usage: cd docs/promo && bun --install=force capture.mjs argos-intro.ko.html argos-intro.ko.mp4
// Needs ffmpeg with libx264 and Playwright's own Chromium (bunx playwright-core install chromium).
// WORKERS=4 browsers by default. The page has window.__argosTimeline and a `bare` look.
import { spawn } from "node:child_process";
import { createWriteStream, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright-core";

const [src, out, fpsArg = "30"] = process.argv.slice(2);
if (!src || !out) {
  console.error("usage: capture.mjs <page.html> <out.mp4> [fps=30]");
  process.exit(1);
}
const fps = Number(fpsArg);
const workers = Number(process.env.WORKERS ?? 4);
const parts = mkdtempSync(join(tmpdir(), "argos-film-"));
const started = Date.now();
const since = () => `${((Date.now() - started) / 1000).toFixed(0)} s`;

async function open() {
  const browser = await chromium.launch();
  // Twice the size, scaled down by the encoder: letters keep their shape while the camera moves.
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 2 });
  page.on("pageerror", (error) => {
    console.error(error);
    process.exit(1);
  });
  await page.goto(`${pathToFileURL(resolve(src)).href}#p0`);
  await page.waitForFunction(() => !!window.__argosTimeline, null, { polling: 100, timeout: 90_000 });
  await page.evaluate(() => {
    document.documentElement.classList.add("bare");
    return document.fonts.ready.then(() => true);
  });
  await page.waitForTimeout(300);
  return { browser, page, cdp: await page.context().newCDPSession(page) };
}

/** Draws the frames from `first` up to `last`, which is not among them, into one file. */
async function draw({ browser, page, cdp }, first, last, file) {
  const to = createWriteStream(file);
  for (let i = first; i < last; i++) {
    // Return nothing: serializing the GSAP timeline back to Node stalls for seconds per frame.
    await page.evaluate((t) => {
      window.__argosTimeline.time(t);
    }, i / fps);
    const { data } = await cdp.send("Page.captureScreenshot", { format: "jpeg", quality: 92, optimizeForSpeed: true });
    if (!to.write(Buffer.from(data, "base64"))) await new Promise((done) => to.once("drain", done));
    if (first === 0 && i % 150 === 0) console.log(`${out}: ${i}/${last} in the first of ${workers} runs, ${since()}`);
  }
  await new Promise((done) => to.end(done));
  await browser.close();
}

try {
  const browsers = await Promise.all(Array.from({ length: workers }, open));
  const seconds = await browsers[0].page.evaluate(() => window.__argosTimeline.duration());
  const frames = Math.round(seconds * fps);
  const edge = (k) => Math.round((frames * k) / workers);
  const files = browsers.map((_, k) => join(parts, `${k}.mjpeg`));
  await Promise.all(browsers.map((browser, k) => draw(browser, edge(k), edge(k + 1), files[k])));
  console.log(`${frames} frames, ${since()}`);
  const encoder = spawn(
    "ffmpeg",
    ["-v", "error", "-y", "-f", "mjpeg", "-framerate", String(fps), "-i", `concat:${files.join("|")}`,
      "-vf", "scale=1920:1080:flags=area+accurate_rnd+full_chroma_int:out_color_matrix=bt709:out_range=tv,format=yuv420p",
      "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
      "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-movflags", "+faststart", out],
    { stdio: "inherit" },
  );
  const code = await new Promise((done) => encoder.on("close", done));
  if (code) throw new Error(`ffmpeg stopped with ${code}`);
  console.log(`${out}: ${seconds.toFixed(2)} s, ${(Bun.file(out).size / 1e6).toFixed(1)} MB, ${since()}`);
} finally {
  rmSync(parts, { recursive: true, force: true });
}
