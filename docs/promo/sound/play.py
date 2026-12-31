"""Plays the score: `synth` makes every tone here."""

import numpy as np

from audio import SR, Bus, high, ramp

HZ = lambda pitch: 440 * 2 ** ((pitch - 69) / 12)


def humans(notes, rng, late=0.007, uneven=0.07):
    """Nobody plays exactly on time, or every note as loud."""
    for note in notes:
        yield max(0, note.t + rng.normal(0, late)), note, float(np.clip(note.loud * rng.normal(1, uneven), 0.1, 1))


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
