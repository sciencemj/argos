# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2", "scipy>=1.15"]
# ///
"""Makes the film's sound from its cues (cues.mjs) and the music (score.py).

Usage: cd docs/promo && uv run sound/make.py ko|en A|B [film.mp4]
Writes sound/<lang>.<A-synth|B-piano>.wav, 48 kHz, -16 LUFS. With a film it also puts the sound to it: <film>.<version>.mp4."""

import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.ndimage import gaussian_filter1d, minimum_filter1d

from audio import SR, db, high, integrated, loudness, low_flat, ramp, room, true_peak, wet
from cues import Cues
from effects import Effects
from play import BANDS
from score import Score

LOUD, PEAK = -16.0, -2.0  # LUFS; dBTP, with some room for what AAC adds
HERE = Path(__file__).parent


def night(cues, n):
    """How much of the night has fallen, for every sample: the film's own curve."""
    t, dark = np.arange(n, dtype=np.float32) / SR, np.zeros(n, np.float32)
    for one in cues.all("night"):
        share = np.clip((t - one["t"]) / one["duration"], 0, 1)
        dark += (one["to"] - dark) * (0.5 - 0.5 * np.cos(np.pi * share))
    return dark


def behind_the_door(x, dark, hz):
    """In the private space it is close and dull, and nearly in the middle."""
    x = x * (1 - dark) + low_flat(x, hz, 1) * dark
    middle = x.mean(0)
    return (middle + (x - middle) * (1 - 0.55 * dark)).astype(np.float32)


def duck(effects):
    """The music makes a little room for a sound: at most 2.5 dB, softly."""
    level = np.sqrt(gaussian_filter1d((effects**2).mean(0), 0.03 * SR, truncate=3))
    return (1 - (1 - db(-2.5)) * np.clip(level / db(-34), 0, 1)).astype(np.float32)


def limit(x, ceiling):
    """Turns down what would go over, from a little before to a little after."""
    need = np.minimum(1, ceiling / np.maximum(true_peak(x), 1e-9)).astype(np.float32)
    reach = int(0.006 * SR)
    x *= gaussian_filter1d(minimum_filter1d(need, 2 * reach + 1), reach / 3, truncate=3)
    return x


def mix(lang, version):
    cues = Cues(lang)
    score = Score(cues)
    stems = BANDS[version][1](score, cues.end)
    n = int(round(cues.end * SR))
    dark = night(cues, n)
    music, send = np.zeros((2, n), np.float32), np.zeros((2, n), np.float32)
    while stems:
        _, (x, level, wetness) = stems.popitem()
        x *= db(level - np.percentile(loudness(x), 90))
        music += x
        send += x * wetness
    # The hall goes with the light: it is another, small room in there.
    music += wet(send * (1 - 0.8 * dark), room(2.6, 1)) + 0.5 * wet(send * dark, room(0.7, 2, 2))
    music = behind_the_door(music, dark, 750)
    effects = Effects(cues, score, cues.end)
    heard = effects.near.x + wet(effects.far.x * (1 - 0.6 * dark), room(1.7, 3))
    heard = behind_the_door(heard, dark, 1500)
    music *= duck(heard)
    out = np.stack([high(a + b, 28) for a, b in zip(music, heard, strict=True)])
    out *= 1.8
    out -= 0.8 / 1.8 * low_flat(out, 4000, 1)  # a little more air on top
    out *= ramp(n, 0.02, 1.5).astype(np.float32)
    gain = db(LOUD - integrated(out))
    for x in (out, music, heard):
        x *= gain
    return limit(out, db(PEAK)), {"music": music, "effects": heard}, cues, score, effects


def main():
    if len(sys.argv) not in (3, 4) or sys.argv[1] not in ("ko", "en") or sys.argv[2] not in BANDS:
        raise SystemExit(__doc__)
    lang, version = sys.argv[1:3]
    out, *_ = mix(lang, version)
    wav = HERE / f"{lang}.{BANDS[version][0]}.wav"
    wavfile.write(wav, SR, out.T)
    peak = 20 * np.log10(true_peak(out).max())
    print(f"{wav}: {out.shape[1] / SR:.2f} s, {integrated(out):.1f} LUFS, {peak:.1f} dBTP")
    if len(sys.argv) == 4:
        film = Path(sys.argv[3])
        to = film.with_name(f"{film.stem}.{BANDS[version][0]}.mp4")
        # fmt: off
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", film, "-i", wav, "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", to], check=True)
        # fmt: on
        print(to)


if __name__ == "__main__":
    main()
