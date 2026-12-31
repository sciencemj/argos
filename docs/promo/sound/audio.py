"""Small tools: a place to put sounds in, filters, loudness, a room."""

import numpy as np
from scipy.signal import butter, oaconvolve, resample_poly, sosfilt, sosfiltfilt

SR = 48000


class Bus:
    """A stereo track of the film's length."""

    def __init__(self, seconds: float):
        self.x = np.zeros((2, int(round(seconds * SR))), np.float32)

    def add(self, t: float, wave: np.ndarray, gain: float = 1.0, pan: float = 0.0):
        """Puts a mono or stereo sound in at `t`, `pan` going from -1 (left) to 1, as loud everywhere."""
        at = int(round(t * SR))
        wave = np.atleast_2d(wave)
        if at < 0:
            wave, at = wave[:, -at:], 0
        n = min(wave.shape[1], self.x.shape[1] - at)
        if n > 0:
            angle = (pan + 1) * np.pi / 4
            sides = np.array([[np.cos(angle)], [np.sin(angle)]]) * np.sqrt(2)
            self.x[:, at : at + n] += (gain * sides * wave[:, :n]).astype(np.float32)


def db(value: float) -> float:
    return 10 ** (value / 20)


def low(x, hz, order=2):
    return sosfilt(butter(order, hz, "low", fs=SR, output="sos"), x)


def high(x, hz, order=2):
    return sosfilt(butter(order, hz, "high", fs=SR, output="sos"), x).astype(np.float32)


def band(x, a, b, order=1):
    return sosfilt(butter(order, (a, b), "band", fs=SR, output="sos"), x)


def low_flat(x, hz, order=2):
    """Without a shift in phase, so that it can be mixed with what it was made of."""
    sos = butter(order, hz, "low", fs=SR, output="sos")
    return np.stack([sosfiltfilt(sos, side).astype(np.float32) for side in x])


def ramp(n: int, attack: float, release: float) -> np.ndarray:
    """Comes in and goes out along a half cosine, in seconds: no clicks."""
    env = np.ones(n)
    for seconds, side in ((attack, slice(None)), (release, slice(None, None, -1))):
        k = min(n, max(2, int(seconds * SR)))
        env[side][:k] *= 0.5 - 0.5 * np.cos(np.pi * np.arange(k) / k)
    return env


# BS.1770 at 48 kHz: how loud it is to an ear.
_K = np.array(
    [
        [1.53512485958697, -2.69169618940638, 1.19839281085285, 1.0, -1.69065929318241, 0.73248077421585],
        [1.0, -2.0, 1.0, 1.0, -1.99004745483398, 0.99007225036621],
    ]
)


def loudness(x: np.ndarray, window: float = 0.4) -> np.ndarray:
    """LUFS in blocks of `window` seconds, four to a window."""
    x = np.atleast_2d(x)
    power = np.zeros(x.shape[1])
    for side in x if len(x) == 2 else (x[0], x[0]):
        heard = sosfilt(_K, side)
        power += np.square(heard, out=heard)
    n = max(1, int(window * SR))
    if len(power) <= n:
        return np.array([-0.691 + 10 * np.log10(power.sum() / n + 1e-12)])
    at = np.arange(0, len(power) - n, max(1, n // 4))
    total = np.cumsum(power, out=power)
    return -0.691 + 10 * np.log10((total[at + n] - total[at]) / n + 1e-12)


def integrated(x: np.ndarray) -> float:
    blocks = loudness(x)
    mean = lambda some: -0.691 + 10 * np.log10(np.mean(10 ** ((some + 0.691) / 10)))
    blocks = blocks[blocks > -70]
    return mean(blocks[blocks > mean(blocks) - 10])


def true_peak(x: np.ndarray) -> np.ndarray:
    """The highest sample of both sides between every two samples."""
    out = np.zeros(x.shape[1], np.float32)
    step, edge = 10 * SR, 64
    for a in range(0, x.shape[1], step):
        lo, hi = max(0, a - edge), min(x.shape[1], a + step + edge)
        fine = np.abs(resample_poly(x[:, lo:hi], 4, 1, axis=1)).max(0).reshape(-1, 4).max(1)
        out[a : min(a + step, x.shape[1])] = fine[a - lo : a - lo + step][: x.shape[1] - a]
    return out


def room(seconds: float, seed: int, dark: float = 1.0) -> np.ndarray:
    """The echo of a room with soft walls: high tones die first. Both ears hear another one."""
    rng = np.random.default_rng(seed)
    n = int(seconds * 1.1 * SR)
    t = np.arange(n) / SR
    out = np.zeros((2, n))
    for (a, b), share, last in (((90, 500), 1.0, 1.0), ((500, 2200), 0.75, 0.85), ((2200, 9000), 0.45 / dark, 0.5)):
        noise = band(rng.standard_normal((2, n)), a, b)
        out += share * noise * 10 ** (-3 * t / (seconds * last))
    grow = 0.5 - 0.5 * np.cos(np.pi * np.minimum(1, t / 0.03))  # it fills, there is no first slap
    out = np.concatenate([np.zeros((2, int(0.018 * SR))), out * grow], axis=1)
    return (out / np.sqrt((out**2).sum(1, keepdims=True))).astype(np.float32)


def wet(x: np.ndarray, echo: np.ndarray) -> np.ndarray:
    return np.stack(
        [oaconvolve(side.astype(np.float32), tail)[: x.shape[1]] for side, tail in zip(x, echo, strict=True)]
    )
