// Renders a promo page to mp4 frame by frame (deterministic, independent of machine speed).
// What moves fast is drawn several times within the frame's half (a 180 degree shutter) and
// averaged, which is motion blur; what rests is drawn once and stays crisp.
// Usage: cd docs/promo && bun --install=force capture.mjs argos-intro.ko.html argos-intro.ko.mp4 [fps] [from] [to]
// The whole film is written a second time, small enough for an attachment on GitHub: argos-intro.ko.github.mp4.
// KEEP=film.mkv keeps the lossless frames. Given that file instead of a page, it only encodes, and draws nothing:
//   SOUND=film.wav bun --install=force capture.mjs film.mkv argos-intro.ko.mp4
// SOUND puts a sound file in, cut or filled up with silence to the film's length. Both limits count it.
// A name that ends in .jpg takes one sharp picture at [from] instead, for a poster: ... poster-ko.jpg 30 5.15
// DRAFT=1 is for looking: half the size, no blur, one file. WORKERS=1 browser by default, with
// some 1.7 GB of memory each: several draw a run of frames each, and one encoder takes them all, so no seam.
// Needs ffmpeg with libx264 and Playwright's own Chromium (bunx playwright-core install chromium).
// The page has window.__argosTimeline, window.__argosMotion and a `bare` look.
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright-core";

const [src, out, fpsArg = "30", fromArg, toArg] = process.argv.slice(2);
if (!src || !out) {
  console.error("usage: capture.mjs <page.html | kept.mkv> <out.mp4> [fps=30] [from s] [to s]");
  process.exit(1);
}
const { KEEP: keep, SOUND: sound } = process.env;
for (const file of [src, sound])
  if (file && !existsSync(file)) {
    console.error(`${file} is not there`);
    process.exit(1);
  }
const fps = Number(fpsArg);
const workers = Number(process.env.WORKERS ?? 1);
const draft = Boolean(process.env.DRAFT);
const SHUTTER = 0.5 / fps;
const [WIDTH, HEIGHT] = [1920, 1080];
const [WIDE, HIGH] = draft ? [WIDTH / 2, HEIGHT / 2] : [WIDTH, HEIGHT];
const SIZE = WIDE * HIGH * 3;
const LIMIT = { film: 25e6, github: 9.5e6 }; // bytes: what the web upload takes, and an attachment on a free plan
const VOICE = { film: 192e3, github: 96e3 }; // bits of sound a second
/** How often a frame is drawn in which something moves by `far` pixels: the faster, the coarser. */
const pictures = (far) => (draft || far < 2 ? 1 : Math.min(18, Math.round(1.4 * Math.sqrt(far))));
const GPU = [
  // Without a GPU a picture takes ten times as long; it is the same one.
  ...(process.platform === "darwin" ? ["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] : []),
  "--disable-gpu-rasterization", // which breaks a letter now and then, and takes more memory
  "--disable-gpu-vsync", "--disable-frame-rate-limit",
];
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
  const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT } });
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

/** Puts the page at `t`. Returns nothing: serializing the GSAP timeline back to Node stalls for seconds per frame.
 * A frame later everything is drawn; at once, a piece of a window may still be missing. */
const show = (page, t) =>
  page.evaluate((t) => {
    window.__argosTimeline.time(t);
    return new Promise((done) => requestAnimationFrame(() => done()));
  }, t);

/** Draws the frames from `first` on into one lossless file, each as often as `samples` says. */
async function draw({ browser, page, cdp }, first, samples, file) {
  const decoder = ffmpeg(["-f", "mjpeg", "-i", "pipe:0", "-vf", `scale=${WIDE}:${HIGH}:flags=area+accurate_rnd+full_chroma_int`, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], ["pipe", "pipe", "inherit"]);
  const encoder = ffmpeg(["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", `${WIDE}x${HIGH}`, "-r", String(fps), "-i", "pipe:0", "-c:v", "libx264rgb", "-qp", "0", "-preset", "ultrafast", file], ["pipe", "inherit", "inherit"]);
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
      await show(page, (first + i) / fps + (SHUTTER * k) / n);
      const { data } = await cdp.send("Page.captureScreenshot", { format: "jpeg", quality: 94, optimizeForSpeed: true });
      await send(decoder.stdin, Buffer.from(data, "base64"));
    }
    if (i % 150 === 0) console.log(`${file.at(-5)}: ${i}/${samples.length}, ${since()}`);
  }
  decoder.stdin.end();
  await Promise.all([averaged, over(encoder)]);
  await browser.close();
}

/** Encodes `seconds` of lossless frames in `list`, with little memory; `voice` is the sound's bits a second, 0 for none. */
const encode = (list, seconds, rate, voice, to) =>
  over(
    ffmpeg(
      ["-f", "concat", "-safe", "0", "-i", list, ...(voice ? ["-i", sound, "-map", "0:v", "-map", "1:a", "-af", "apad", "-t", String(seconds), "-c:a", "aac", "-b:a", String(voice), "-ar", "48000", "-ac", "2"] : []),
        "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-c:v", "libx264", "-preset", draft ? "veryfast" : "slow", "-threads", "4", "-rc-lookahead", "20", ...rate, "-movflags", "+faststart", ...to],
      "inherit",
    ),
  );
/** Whether `file` keeps to its limit. */
function fits(file, limit) {
  const { size } = statSync(file);
  console.log(`${file}: ${(size / 1e6).toFixed(2)} MB of ${limit / 1e6}, ${since()}`);
  return size <= limit;
}

/** Draws the page: its lossless files, their length in seconds and whether that is the whole film. */
async function film() {
  const browsers = await Promise.all(Array.from({ length: workers }, open));
  const seconds = await browsers[0].page.evaluate(() => window.__argosTimeline.duration());
  const [start, stop] = [Math.round(Number(fromArg ?? 0) * fps), Math.round(Number(toArg ?? seconds) * fps)];
  const moves = await browsers[0].page.evaluate(
    ([start, stop, fps, shutter]) => Array.from({ length: stop - start }, (_, i) => window.__argosMotion?.((start + i) / fps, (start + i) / fps + shutter) ?? 0),
    [start, stop, fps, SHUTTER],
  );
  const samples = moves.map(pictures);
  const total = samples.reduce((a, b) => a + b, 0);
  console.log(`${samples.length} frames of ${total} pictures`);
  // Each browser gets as much to draw, not as many frames.
  const edges = [0];
  let sum = 0;
  for (const [i, cost] of samples.entries()) if ((sum += cost) >= (total * edges.length) / workers && edges.length < workers) edges.push(i + 1);
  const files = browsers.map((_, k) => join(parts, `${k}.mkv`));
  await Promise.all(browsers.map((browser, k) => draw(browser, start + edges[k], samples.slice(edges[k], edges[k + 1]), files[k])));
  console.log(`drawn, ${since()}`);
  return { files, seconds: samples.length / fps, whole: samples.length === Math.round(seconds * fps) };
}
/** The same for frames that were kept. */
function kept() {
  const seconds = Number(execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src]));
  return { files: [resolve(src)], seconds, whole: true };
}

async function still(t) {
  const { browser, page } = await open();
  await show(page, t);
  await page.waitForTimeout(500); // the pictures of an iframe that was unseen until now
  await page.screenshot({ path: out, quality: 88 });
  await browser.close();
}
async function render() {
  const { files, seconds, whole } = src.endsWith(".mkv") ? kept() : await film();
  const list = join(parts, "list.txt");
  writeFileSync(list, files.map((file) => `file '${file}'`).join("\n"));
  if (keep) await over(ffmpeg(["-f", "concat", "-safe", "0", "-i", list, "-c", "copy", keep], "inherit"));
  // As good as fits.
  for (let crf = draft ? 26 : 21; ; crf++) {
    await encode(list, seconds, ["-crf", String(crf)], sound ? VOICE.film : 0, [out]);
    if (fits(out, LIMIT.film)) break;
  }
  if (!draft && whole) {
    // The bits there are for a second, less a little for the file around them, less the sound.
    const voice = sound ? VOICE.github : 0;
    const rate = ["-b:v", String(Math.floor((LIMIT.github * 0.97 * 8) / seconds - voice)), "-passlogfile", join(parts, "pass")];
    const small = out.replace(/\.mp4$/, ".github.mp4");
    await encode(list, seconds, [...rate, "-pass", "1"], 0, ["-f", "null", "-"]);
    await encode(list, seconds, [...rate, "-pass", "2"], voice, [small]);
    if (!fits(small, LIMIT.github)) throw new Error(`${small} is over its limit`);
  }
}

try {
  await (out.endsWith(".jpg") ? still(Number(fromArg ?? 0)) : render());
} finally {
  rmSync(parts, { recursive: true, force: true });
}
