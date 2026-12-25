"""Who plays the score: `synth` makes every tone here, `piano` plays CC0 samples of an upright and a string section."""

import urllib.parse
import urllib.request
import warnings
from functools import cache
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.ndimage import map_coordinates

from audio import SR, Bus, high, low, ramp

warnings.simplefilter("ignore", wavfile.WavFileWarning)  # the samples carry chunks of their editor

HZ = lambda pitch: 440 * 2 ** ((pitch - 69) / 12)


def humans(notes, rng, late=0.007, uneven=0.07):
    """Nobody plays exactly on time, or every note as loud."""
    for note in notes:
        yield max(0, note.t + rng.normal(0, late)), note, float(np.clip(note.loud * rng.normal(1, uneven), 0.1, 1))


# Synthesized ------------------------------------------------------------------------------------


def electric(pitch, length, loud):
    """A soft electric piano: a tone that bends another, less and less, and the tine that is struck."""
    n = int((length + 0.9) * SR)
    t, f = np.arange(n) / SR, HZ(pitch)
    fade = 1.5 * (220 / f) ** 0.45
    bend = (0.3 + 1.1 * loud) * np.exp(-t / 0.3) + 0.12
    voice = lambda w: np.sin(w + bend * np.sin(w)) + 0.1 * np.sin(2 * w) * np.exp(-t / (fade / 2))
    w = 2 * np.pi * f * t
    middle = voice(w) + 0.16 * loud * np.sin(w * 6.98) * np.exp(-t / 0.07)
    # The same tone in the middle, and what is a hair apart only at the sides: it stays whole in mono.
    sides = [middle + 0.25 * voice(w * shift) for shift in (0.9988, 1.0012)]
    sway = 1 + 0.09 * np.sin(2 * np.pi * 4.1 * t) * np.array([[1], [-1]])
    body = np.exp(-t / fade) * np.where(t < length, 1, np.exp(-(t - length) / 0.22))
    return np.array(sides) * sway * body * ramp(n, 0.005, 0.08) * loud**1.2


def pluck(pitch, loud):
    """The pulse: a short, round, muted string."""
    n = int(0.55 * SR)
    t, f = np.arange(n) / SR, HZ(pitch)
    w = 2 * np.pi * f * t
    tone = (
        np.sin(w) * np.exp(-t / 0.16)
        + 0.35 * loud * np.sin(2 * w) * np.exp(-t / 0.07)
        + 0.2 * loud * np.sin(5 * w) * np.exp(-t / 0.03)
    )
    return tone * ramp(n, 0.004, 0.1) * loud


def warm(pitch, length, level, rng):
    """A pad: three strings a hair apart, whose upper tones come late and stay soft."""
    n = int((length + 1.3) * SR)
    t, f = np.arange(n) / SR, HZ(pitch)
    out = np.zeros((2, n))
    drift = 1 + 0.12 * np.sin(2 * np.pi * rng.uniform(0.07, 0.16) * t + rng.uniform(0, 6))
    opening = 0.6 + 0.4 * np.minimum(1, t / 1.6)
    for shift, sides in ((0.9978, (0.95, 0.3)), (1.0, (0.65, 0.65)), (1.0023, (0.3, 0.95))):
        voice = np.zeros(n)
        for k in range(1, 11):
            if (soft := 1 / k / (1 + (k * f / (900 + 1100 * level)) ** 2)) > 0.004:
                voice += soft * (opening if k > 1 else 1) * np.sin(2 * np.pi * f * shift * k * t + rng.uniform(0, 6.28))
        out += np.outer(sides, voice)
    return out * drift * ramp(n, 0.75, 1.3) * level


def round_bass(pitch, length, level):
    n = int((length + 0.25) * SR)
    t, w = np.arange(n) / SR, 2 * np.pi * HZ(pitch) * np.arange(n) / SR
    tone = np.sin(w) + 0.32 * np.sin(2 * w) * np.exp(-t / 0.9) + 0.12 * np.sin(3 * w) * np.exp(-t / 0.4)
    return np.tanh(tone * (0.35 + 0.65 * np.exp(-t / 1.6))) * ramp(n, 0.018, 0.28) * level


def synth(score, seconds):
    rng = np.random.default_rng(4)
    tune, pulse, pad, bass = (Bus(seconds) for _ in range(4))
    for t, note, loud in humans(score.tune(), rng):
        tune.add(t, electric(note.pitch, note.length, loud), pan=(note.pitch - 74) / 60)
    for i, (t, note, loud) in enumerate(humans(score.pulse(), rng, 0.005, 0.12)):
        pulse.add(t, pluck(note.pitch, loud), pan=0.3 * (-1) ** i)
    for start, end, pitch, level in score.held():
        pad.add(start - 0.18, warm(pitch, end - start + 0.18, level, rng))
    for start, end, pitch, _, level in score.chords:
        if pitch:
            bass.add(start, round_bass(pitch if pitch > 34 else pitch + 12, end - start - 0.05, level))
            if pitch <= 34:
                bass.add(start, round_bass(pitch, end - start - 0.05, level * 0.55))
    # each with how loud it is, in LUFS where it is loud, and how much of it goes to the room
    return {
        "tune": (tune.x, -21.5, 0.34),
        "pulse": (pulse.x, -29, 0.3),
        "pad": (high(pad.x, 160, 1), -27, 0.3),
        "bass": (bass.x, -27.5, 0.05),
    }


# Sampled ----------------------------------------------------------------------------------------

# VSCO 2: Community Edition, Versilian Studios (Sam Gossner) and Ivy Audio (Simon Dalzell), CC0 1.0.
SOURCE = "https://raw.githubusercontent.com/sgossner/VSCO-2-CE/440300901dfe9275fd84e0b7763af1f8443ae62e/"
SAMPLES = Path(__file__).parent / "samples"
# The pitch of every sample there is, as its file says it (the strings are named an octave low).
UPRIGHT = {21 + 2 * n: f"Keys/Upright Piano/Player_dyn2_rr1_{n:03}.wav" for n in range(4, 36, 2)}
CELLO = {36: "C1", 40: "E1", 43: "G1", 47: "B1", 50: "D2", 53: "F2", 57: "A2", 60: "C3", 64: "E3"}
VIOLA = {52: "E2", 55: "G2", 59: "B2", 62: "D3", 65: "F3", 69: "A3", 72: "C4"}
VIOLIN = {62: "D3", 66: "F#3", 69: "A3", 72: "C4", 76: "E4", 79: "G4"}
CONTRABASS = {30: "F#0", 31: "G0", 34: "A#0", 36: "C1", 38: "D1", 40: "E1", 42: "F#1", 44: "G#1", 45: "A1", 49: "C#2"}
CELLO = {p: f"Strings/Cello Section/susvib/susvib_{name}_v1_1.wav" for p, name in CELLO.items()}
VIOLA = {p: f"Strings/Viola Section/susvib/ViolaEns_susvib_{name}_v1_1.wav" for p, name in VIOLA.items()}
VIOLIN = {p: f"Strings/Violin Section/susVib/VlnEns_susVib_{name}_v1.wav" for p, name in VIOLIN.items()}
CONTRABASS = {p: f"Strings/Solo Contrabass/SusVib/BKCtbss_SusVib_{name}_v1_rr1.wav" for p, name in CONTRABASS.items()}


@cache
def sampled(kind: str, pitch: int, seconds: float) -> np.ndarray:
    """The nearest sample, tuned to `pitch`, from its first sound on, all as loud as each other."""
    files = globals()[kind]
    near = min(files, key=lambda p: abs(p - pitch))
    file = SAMPLES / files[near]
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(SOURCE + urllib.parse.quote(files[near]), timeout=60) as answer:
            part = file.with_suffix(".part")
            part.write_bytes(answer.read())
            part.rename(file)
    rate, x = wavfile.read(file)
    shift = pitch - near + (0.14 if kind == "UPRIGHT" and near < 50 else 0)  # its low strings are that flat
    x = x[: int(rate * (seconds + 1) * 2 ** (shift / 12))].astype(np.float64).T
    first = np.argmax(np.abs(x).max(0) > np.abs(x[:, :rate]).max() * 0.02)
    x = x[:, max(0, first - rate // 200) :]
    faster = rate / SR * 2 ** (shift / 12)
    at = np.arange(min(int(x.shape[1] / faster), int(seconds * SR))) * faster
    x = np.stack(
        [map_coordinates(side, [at], order=3) for side in x]
    )  # an FFT would keep hundreds of MB for its tables
    x = x.mean(0) + (x - x.mean(0)) * (0.5 if kind == "UPRIGHT" else 0.75)  # not from ear to ear
    a, b = (0, 0.5) if kind == "UPRIGHT" else (0.5, 3)
    return (x / np.sqrt((x[:, int(a * SR) : int(b * SR)] ** 2).mean()) * 0.1).astype(np.float32)


def felt(pitch, length, loud):
    """The upright with felt between hammer and string: the softer it is played, the darker it is."""
    x = sampled("UPRIGHT", pitch, 5.0)
    n = min(x.shape[1], int((length + 0.7) * SR))
    t = np.arange(n) / SR
    damped = np.where(t < length, 1, np.exp(-(t - length) / 0.16))
    return low(x[:, :n], 1000 + 5000 * loud + 4 * HZ(pitch) * loud, 1) * damped * ramp(n, 0.003, 0.1) * loud**1.4


def bowed(kind, pitch, length, level, attack=0.55):
    x = low(sampled(kind, pitch, 8.6), 6000, 1)
    n = min(x.shape[1], int((length + 0.9) * SR))
    return x[:, :n] * ramp(n, attack, 0.95) * level


def piano(score, seconds):
    rng = np.random.default_rng(4)
    tune, pulse, pad, bass = (Bus(seconds) for _ in range(4))
    for t, note, loud in humans(score.tune(), rng, 0.009):
        tune.add(t, felt(note.pitch, max(note.length, 0.9), loud))
    for t, note, loud in humans(score.pulse(), rng, 0.007, 0.12):
        pulse.add(t, felt(note.pitch, score.chord(note.t)[1] - note.t, loud * 0.8))  # the pedal goes with the chord
    for start, end, pitch, level in score.held():
        kind, pan = ("CELLO", 0.28) if pitch < 58 else ("VIOLA", 0.1) if pitch < 66 else ("VIOLIN", -0.28)
        pad.add(start - 0.25, bowed(kind, pitch, end - start + 0.25, level), pan=pan)
        if pitch >= 66 and level > 0.77:  # where the picture is wide, the violins an octave above
            pad.add(start - 0.2, bowed("VIOLIN", pitch + 12, end - start + 0.2, level * 0.3, 0.9), pan=-0.35)
    for start, end, pitch, _, level in score.chords:
        if pitch:
            bass.add(start, felt(pitch if pitch > 36 else pitch + 12, end - start, 0.5 * level + 0.2))
            bass.add(start - 0.15, bowed("CONTRABASS", pitch, end - start + 0.1, level * 0.55, 0.4), pan=0.2)
    return {
        "tune": (tune.x, -22, 0.32),
        "pulse": (pulse.x, -29.5, 0.3),
        "pad": (high(pad.x, 120, 1), -25.5, 0.34),
        "bass": (bass.x, -27.5, 0.1),
    }


BANDS = {"A": ("A-synth", synth), "B": ("B-piano", piano)}
