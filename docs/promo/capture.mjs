// Renders a promo page to mp4 frame by frame (deterministic, independent of machine speed):
// several browsers each draw a run of frames, and one encoder takes them all, so no seam.
// What moves fast is drawn several times within the frame's half (a 180 degree shutter) and
// averaged, which is motion blur; what rests is drawn once and stays crisp.
// Usage: cd docs/promo && bun --install=force capture.mjs argos-intro.ko.html argos-intro.ko.mp4 [fps] [from] [to]
// Needs ffmpeg with libx264 and Playwright's own Chromium (bunx playwright-core install chromium).
// WORKERS=4 browsers by default. The page has window.__argosTimeline, window.__argosMotion and a `bare` look.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright-core";

const [src, out, fpsArg = "30", fromArg, toArg] = process.argv.slice(2);
if (!src || !out) {
  console.error("usage: capture.mjs <page.html> <out.mp4> [fps=30] [from s] [to s]");
  process.exit(1);
}
const fps = Number(fpsArg);
const workers = Number(process.env.WORKERS ?? 4);
const SHUTTER = 0.5 / fps;
const STEP = 2.2; // pixels of the frame between two samples, up to MOST of them
const MOST = 32;
const [WIDTH, HEIGHT] = [1920, 1080];
const SIZE = WIDTH * HEIGHT * 3;
// Without a GPU a picture takes ten times as long; it is the same one.
const GPU = process.platform === "darwin" ? ["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist", "--enable-gpu-rasterization"] : [];
const parts = mkdtempSync(join(tmpdir(), "argos-film-"));
const started = Date.now();
const since = () => `${((Date.now() - started) / 1000).toFixed(0)} s`;
const ffmpeg = (args, stdio) => spawn("ffmpeg", ["-v", "error", "-y", ...args], { stdio });
const over = (child) => new Promise((done, fail) => child.on("close", (code) => (code ? fail(new Error(`ffmpeg stopped with ${code}`)) : done())));
const send = async (stream, data) => {
  if (!stream.write(data)) await new Promise((done) => stream.once("drain", done));
};

async function open() {
  const browser = await chromium.launch({ args: GPU });
  // Twice the size, scaled down by the encoder: letters keep their shape while the camera moves.
  const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT }, deviceScaleFactor: 2 });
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

/** Draws the frames from `first` up to `last`, which is not among them, into one lossless file. */
async function draw({ browser, page, cdp }, first, last, file) {
  const samples = await page.evaluate(
    ([first, last, fps, shutter, step, most]) => {
      const moved = window.__argosMotion ?? (() => 0);
      return Array.from({ length: last - first }, (_, i) => {
        const far = moved((first + i) / fps, (first + i) / fps + shutter);
        return far < 1.2 ? 1 : Math.min(most, Math.ceil(far / step) + 1);
      });
    },
    [first, last, fps, SHUTTER, STEP, MOST],
  );
  const decoder = ffmpeg(["-f", "mjpeg", "-i", "pipe:0", "-vf", `scale=${WIDTH}:${HEIGHT}:flags=area+accurate_rnd+full_chroma_int`, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], ["pipe", "pipe", "inherit"]);
  const encoder = ffmpeg(["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", `${WIDTH}x${HEIGHT}`, "-r", String(fps), "-i", "pipe:0", "-c:v", "libx264rgb", "-qp", "0", "-preset", "ultrafast", file], ["pipe", "inherit", "inherit"]);
  const averaged = (async () => {
    const sum = new Uint16Array(SIZE);
    let [frame, sample, at] = [0, 0, 0];
    for await (const chunk of decoder.stdout)
      for (let i = 0; i < chunk.length; ) {
        const until = Math.min(chunk.length, i + SIZE - at);
        while (i < until) sum[at++] += chunk[i++];
        if (at < SIZE) continue;
        at = 0;
        if (++sample < samples[frame]) continue;
        const mean = Buffer.allocUnsafe(SIZE);
        const n = samples[frame++];
        for (let j = 0; j < SIZE; j++) mean[j] = (sum[j] + (n >> 1)) / n;
        sum.fill(0);
        sample = 0;
        await send(encoder.stdin, mean);
      }
    encoder.stdin.end();
  })();
  for (const [i, n] of samples.entries()) {
    for (let k = 0; k < n; k++) {
      // Return nothing: serializing the GSAP timeline back to Node stalls for seconds per frame.
      // A frame later everything is drawn; at once, a piece of a window may still be missing.
      await page.evaluate((t) => {
        window.__argosTimeline.time(t);
        return new Promise((done) => requestAnimationFrame(() => done()));
      }, (first + i) / fps + (SHUTTER * k) / n);
      const { data } = await cdp.send("Page.captureScreenshot", { format: "jpeg", quality: 94, optimizeForSpeed: true });
      await send(decoder.stdin, Buffer.from(data, "base64"));
    }
    if (i % 60 === 0) console.log(`${file.at(-5)}: ${i}/${last - first}, ${since()}`);
  }
  decoder.stdin.end();
  await Promise.all([averaged, over(encoder)]);
  await browser.close();
  return samples;
}

try {
  const browsers = await Promise.all(Array.from({ length: workers }, open));
  const seconds = await browsers[0].page.evaluate(() => window.__argosTimeline.duration());
  const [start, stop] = [Math.round(Number(fromArg ?? 0) * fps), Math.round(Number(toArg ?? seconds) * fps)];
  // Each gets as much to draw, not as many frames.
  const costs = await browsers[0].page.evaluate(
    ([start, stop, fps, shutter, step, most]) => Array.from({ length: stop - start }, (_, i) => Math.min(most, Math.ceil((window.__argosMotion?.((start + i) / fps, (start + i) / fps + shutter) ?? 0) / step) + 1)),
    [start, stop, fps, SHUTTER, STEP, MOST],
  );
  const total = costs.reduce((a, b) => a + b, 0);
  const edges = [start];
  let sum = 0;
  for (const [i, cost] of costs.entries()) if ((sum += cost) >= (total * edges.length) / workers && edges.length < workers) edges.push(start + i + 1);
  edges.push(stop);
  const files = browsers.map((_, k) => join(parts, `${k}.mkv`));
  const samples = await Promise.all(browsers.map((browser, k) => draw(browser, edges[k], edges[k + 1], files[k])));
  console.log(`${stop - start} frames of ${samples.flat().reduce((a, b) => a + b, 0)} pictures, ${since()}`);
  const list = join(parts, "list.txt");
  writeFileSync(list, files.map((file) => `file '${file}'`).join("\n"));
  await over(
    ffmpeg(
      ["-f", "concat", "-safe", "0", "-i", list,
        "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-movflags", "+faststart", out],
      "inherit",
    ),
  );
  console.log(`${out}: ${((stop - start) / fps).toFixed(2)} s, ${(Bun.file(out).size / 1e6).toFixed(1)} MB, ${since()}`);
} finally {
  rmSync(parts, { recursive: true, force: true });
}
