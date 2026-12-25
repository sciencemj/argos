# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2", "scipy>=1.15", "matplotlib"]
# ///
"""Measures a finished sound, for whoever cannot listen, and fails if a number is out of bounds.

Usage: cd docs/promo && uv run sound/check.py ko|en A|B [picture.png]"""

import re
import subprocess
import sys
from collections import defaultdict

import numpy as np

from audio import SR, band, loudness, true_peak
from make import HERE, mix
from play import BANDS
from score import SCENES

FRAME = 1 / 30
problems = []


def expect(good, text):
    print(("ok    " if good else "WRONG ") + text)
    if not good:
        problems.append(text)


def level(x, t, before=0.0, after=0.35, window=0.05):
    part = x[:, max(0, int((t - before) * SR)) : int((t + after) * SR)]
    return loudness(part, window).max() if part.shape[1] > window * SR else -120.0


def onset(x, t):
    """When something starts near `t`: where 5 ms hold the most more than the 5 ms before, over what else sounds there."""
    a, n = max(0, int((t - 0.06) * SR)), int(0.005 * SR)
    total = np.concatenate([[0], np.cumsum((x[:, a : a + int(0.13 * SR)].astype(np.float64) ** 2).mean(0))])
    blocks = np.sqrt((total[n:] - total[:-n]) / n)
    return (a + n + np.argmax(blocks[n:] - blocks[:-n])) / SR


def main():
    lang, version = sys.argv[1:3]
    out, parts, cues, score, effects = mix(lang, version)
    music, heard = parts["music"], parts["effects"]
    # As others measure it
    said = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            HERE / f"{lang}.{BANDS[version][0]}.wav",
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    ).stderr
    whole, spread, peak = (float(re.findall(rf"{name}:\s+(-?[\d.]+)", said)[-1]) for name in ("I", "LRA", "Peak"))
    expect(abs(whole + 16) <= 1, f"loudness {whole} LUFS, range {spread} LU")
    expect(peak <= -1.5, f"true peak {peak} dBTP (here {20 * np.log10(true_peak(out).max()):.2f})")
    expect(
        np.abs(out).max() < 0.99 and np.abs(out.mean(1)).max() < 1e-4,
        f"no clipping, DC {np.abs(out.mean(1)).max():.1e}",
    )
    mono = np.stack([out.mean(0)] * 2)
    lost = loudness(out, 3) - loudness(mono, 3)
    expect(
        lost.max() < 3,
        f"in mono it loses {np.median(lost):.1f} LU, at most {lost.max():.1f}; correlation {np.corrcoef(out)[0, 1]:.2f}",
    )
    top = 10 * np.log10((band(out, 6000, 20000, 4) ** 2).mean() / (out**2).mean())
    expect(top < -30, f"above 6 kHz: {top:.0f} dB of the whole")
    expect(np.abs(out[:, :48]).max() < 0.01 and np.abs(out[:, -480:]).max() < 0.002, "starts and ends in silence")
    # Sounds against their cues, among those that nothing else covers
    late = defaultdict(list)
    slow = ("air", "night", "light", "send", "rise")
    spans = [(t - 0.08, end) if name.startswith(slow) else (t - 0.08, t + 0.09) for name, _, t, end, _ in effects.log]
    for name, cue, t, _, _ in effects.log:
        if name not in ("release", "settle") and not name.startswith(slow) and sum(a < t < b for a, b in spans) == 1:
            late[name].append(onset(effects.near.x, t) - cue)
    for name, all_ in late.items():
        expect(
            max(map(abs, all_)) <= FRAME,
            f"{name}: {len(all_)} measured, off by {1000 * np.mean(all_):+.0f} ms, at most {1000 * max(all_, key=abs):+.0f}",
        )
    # Chords against scenes
    starts = [c[0] for c in score.chords]
    off = [min(starts, key=lambda s: abs(s - t)) - t for t in score.scenes]
    expect(
        max(map(abs, off)) <= FRAME,
        f"a chord changes with each of the {len(off) - 1} scenes and the logo, off by {1000 * max(map(abs, off)):.0f} ms at most",
    )
    print("      tempo", " ".join(f"{bpm:.0f}" for bpm, _ in score.tempo))
    # Pitches against the chord
    for name, _, t, _, pitches in effects.log:
        _, _, bass, voices, _ = score.chord(t)
        tune = [n.pitch for n in score.tune() if n.t - 0.4 < t < n.t + n.length]
        for p in pitches:
            rub = [v for v in [*voices, *tune, bass] if v and ((p - v) % 12 == 1 or p - v in (-1, 11, -11))]
            if rub:
                expect(False, f"{name} at {t:.2f}: {p} rubs against {rub}")
    # Balance: how far the loudest 50 ms of a sound are from the music there
    by_name = defaultdict(list)
    for name, _, t, _, _ in effects.log:
        long = 1.2 if name.startswith(("air", "night", "light")) else 0.12
        by_name[name].append((level(heard, t, 0, long), level(music, t, 0, long)))
    print("      sound: how many, LUFS, against the music")
    for name, pairs in by_name.items():
        own = np.array(pairs)[:, 0]
        over = own - np.array(pairs)[:, 1]
        print(
            f"      {name:12} {len(own):3} {own.mean():6.1f} {over.mean():+6.1f}  ({over.min():+.0f} to {over.max():+.0f})"
        )
    print("      scene: music, effects, together (LUFS)")
    edges = [*score.scenes, cues.end]
    for scene, a, b in zip(SCENES, edges, edges[1:], strict=False):
        cut = slice(int(a * SR), int(b * SR))
        levels = [10 * np.log10(np.mean(10 ** (loudness(x[:, cut]) / 10))) for x in (music, heard, out)]
        print(f"      {scene.name:8}", *(f"{one:6.1f}" for one in levels))
    if len(sys.argv) > 3:
        picture(sys.argv[3], out, music, heard, cues, score, effects)
    if problems:
        raise SystemExit(f"{len(problems)} wrong")


def picture(to, out, music, heard, cues, score, effects):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from scipy.signal import spectrogram

    fig, (a, b, c) = plt.subplots(3, 1, figsize=(24, 15), sharex=True, height_ratios=(3, 2, 2))
    for ax, x, title in ((a, out, "all"), (c, heard, "effects")):
        f, t, s = spectrogram(x.mean(0), SR, nperseg=4096, noverlap=2048)
        ax.pcolormesh(
            t[::1], f[1:900], 10 * np.log10(s[1:900] + 1e-14), vmin=-115, vmax=-45, cmap="magma", rasterized=True
        )
        ax.set(yscale="log", ylim=(40, 10000), title=title)
    for x, color, name in ((music, "tab:blue", "music"), (heard, "tab:orange", "effects"), (out, "black", "all")):
        l = loudness(x, 0.1)
        b.plot(np.arange(len(l)) * 0.025 + 0.05, l, color=color, lw=0.8, label=name)
    b.set(ylim=(-60, -8), title="loudness, 100 ms")
    b.legend()
    for scene, t in zip(SCENES, score.scenes, strict=True):
        for ax in (a, b, c):
            ax.axvline(t, color="white" if ax is not b else "black", lw=0.8)
        b.text(t + 0.1, -10, scene.name)
    for start, *_ in score.chords:
        b.axvline(start, color="gray", lw=0.4, ls=":")
    b.set(xlim=(0, cues.end), xticks=range(0, int(cues.end) + 1, 2))
    fig.tight_layout()
    fig.savefig(to, dpi=70)


if __name__ == "__main__":
    main()
