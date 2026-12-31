"""The film's own sounds, few and soft, each made for what is seen. When they come is read from the cues.

What has a pitch takes it from the chord that the music has there. Each sound says how loud it is (LUFS in its loudest
50 ms), so that the balance is written down here and not hidden in the way a sound is made."""

import numpy as np

from audio import SR, Bus, band, db, loudness, low, ramp

ASKED = ("browser.ask", "control.ask")  # what stands there until the user says yes
# How the air of a move goes from side to side, and how loud it is. Into the depth it opens to both sides instead.
AIR = {
    "unfold": ((0, 0), 0), "dive": ((0, 0), 1), "box": ((0.55, -0.55), 0), "flip": ((0.6, -0.6), 0), "through": ((0, 0), 1),
    "shut": ((0.6, -0.3), 0), "over": ((0, 0.1), -4), "tip": ((0, 0), -1), "hinge": ((-0.4, 0.55), -1), "fold": ((0.2, 0), -2),
}  # fmt: skip
WIDE = {"unfold", "dive", "through"}


class Effects:
    def __init__(self, cues, score, seconds):
        self.cues, self.score = cues, score
        self.rng = np.random.default_rng(31)
        self.near, self.far = Bus(seconds), Bus(seconds)  # as it is, and what the room gets of it
        self.log = []  # (name, time of its cue, when it starts and ends, pitches): for check.py
        self.presses()
        self.keys()
        self.cards()
        self.tones()
        self.clock()
        self.air()
        self.dusk()

    def put(self, name, t, wave, level, pan=0.0, room=0.2, cue=None, pitches=()):
        wave = np.atleast_2d(wave)
        gain = db(level - loudness(wave, 0.05).max())
        self.near.add(t, wave, gain, pan)
        self.far.add(t, wave, gain * room, pan * 0.6)
        self.log.append((name, t if cue is None else cue, t, t + wave.shape[1] / SR, tuple(pitches)))

    def noise(self, seconds):
        return self.rng.standard_normal(int(seconds * SR))

    def tap(self, body, bright, seconds=0.09, wood=0.02):
        """Something small meets something soft: a body with a pitch of its own, never twice the same, and a brush."""
        n = int(seconds * SR)
        t = np.arange(n) / SR
        body *= self.rng.uniform(0.93, 1.07)
        tone = np.sin(2 * np.pi * body * t * (1 + 0.12 * np.exp(-t / 0.01))) * np.exp(-t / wood)
        brush = low(self.noise(seconds), bright * self.rng.uniform(0.85, 1.15), 2) * np.exp(-t / (wood * 0.35))
        return (tone + 1.6 * brush / np.abs(brush).max()) * ramp(n, 0.0012, 0.02)

    def mallet(self, pitch, seconds=1.5, soft=0.5):
        """Felt on a wooden bar: nearly a sine."""
        n = int(seconds * SR)
        t, f = np.arange(n) / SR, 440 * 2 ** ((pitch - 69) / 12)
        w = 2 * np.pi * f * t
        tone = (
            np.sin(w) * np.exp(-t / 0.42)
            + 0.16 * np.sin(2 * w) * np.exp(-t / 0.2)
            + 0.1 * soft * np.sin(3.93 * w) * np.exp(-t / 0.03)
        )
        return tone * ramp(n, 0.004, 0.3)

    # What is done by hand ---------------------------------------------------------------------------

    def presses(self):
        for one in self.cues.all("press"):
            pan = (one["x"] - 0.5) * 0.7
            self.put("press", one["t"], self.tap(210, 2600), -32, pan, cue=one["t"])
            self.put("release", one["t"] + self.rng.uniform(0.07, 0.1), self.tap(290, 2200, 0.06, 0.012), -39, pan)
        # The agent has a lighter touch than the user.
        for one in self.cues.all("agent"):
            self.put("agent", one["t"], self.tap(420, 1500, 0.08, 0.016), -35, 0.15, 0.5, cue=one["t"])

    def keys(self):
        """The film types faster than hands do: only as many keys are heard as a quick hand would strike."""
        for one in self.cues.all("type"):
            last, gap = -1.0, 0.0
            for t, space in zip(one["keys"], one["spaces"], strict=True):
                if t - last < gap:
                    continue
                last, gap = t, self.rng.uniform(0.07, 0.125)
                body, bright = (150, 1300) if space else (self.rng.uniform(200, 330), self.rng.uniform(1600, 2600))
                self.put(
                    "key",
                    t,
                    self.tap(body, bright, 0.07, 0.013),
                    self.rng.normal(-37.5, 1.3) + (1.5 if space else 0),
                    self.rng.uniform(-0.22, 0.22),
                    0.12,
                    cue=t,
                )
        # A message is sent when its bubble starts to fly.
        for one in self.cues.all("lift", part="bubble", duration=0):
            t = one["t"]
            n = int(0.42 * SR)
            x = np.arange(n) / n
            rise = np.sin(np.pi * x**0.6) ** 2
            breath = low(band(self.noise(0.42), 350, 1500), 2200) * rise
            side = 0.35 * (2 * x - 1)
            self.put(
                "send",
                t,
                np.stack([breath * np.sqrt(0.5 - side / 2), breath * np.sqrt(0.5 + side / 2)]),
                -33 - 4 * (one["window"] == "private"),
                room=0.4,
                cue=t,
            )

    # What moves by itself ---------------------------------------------------------------------------

    def cards(self):
        """A card that rises: a little air under it, and a touch where it comes to rest. With a press, that is enough."""
        pressed = [p["t"] for p in self.cues.all("press")]
        for one in self.cues.all("lift"):
            t, ease = one["t"], one["ease"].split(".")[0]
            if any(0 <= t - p < 0.1 for p in pressed) or ease not in ("back", "land", "drop"):
                continue
            height = min(1.0, one.get("z", 60) / 150)
            if ease == "back":
                n = int(0.3 * SR)
                x = np.arange(n) / n
                puff = low(self.noise(0.3), 420 + 260 * height, 2) * np.sin(np.pi * x**0.55) ** 2
                self.put("rise", t, puff, -37 + 5 * height, self.rng.uniform(-0.15, 0.15), 0.3, cue=t)
                self.put(
                    "settle",
                    t + 0.62 * one["duration"],
                    self.tap(175 + 60 * height, 900, 0.09, 0.024),
                    -40 + 4 * height,
                    0,
                    0.3,
                )
            else:  # it falls into its place
                down = t + one["duration"] * (0.62 if ease == "drop" else 0.55)
                heavy = ease == "land"
                self.put(
                    "land",
                    down,
                    self.tap(
                        105 if heavy else self.rng.uniform(165, 235),
                        700 if heavy else 1200,
                        0.16,
                        0.035 if heavy else 0.022,
                    ),
                    -33 if heavy else self.rng.normal(-37, 1),
                    self.rng.uniform(-0.2, 0.2),
                    0.3,
                )

    def clock(self):
        """The time of day runs on: a tick for every half hour it passes, as slow and as fast as the hand."""
        now = 8.0
        for one in self.cues.all("hour"):
            for half in np.arange(np.floor(now * 2) / 2 + 0.5, one["to"] + 1e-6, 0.5):
                share = (half - now) / (one["to"] - now)
                # When the film's ease (power2.inOut, a cubic) has come that far.
                x = np.cbrt(share / 4) if share < 0.5 else 1 - np.cbrt((1 - share) / 4)
                t = one["t"] + x * one["duration"]
                self.put(
                    "tick",
                    t,
                    self.tap(880, 2400, 0.03, 0.004),
                    self.rng.normal(-48, 1) + (2.5 if half % 1 == 0 else 0),
                    0.25,
                    0.25,
                    cue=t,
                )
            now = one["to"]

    def air(self):
        """The air of a move is noise that has the picture's own speed: it swells and stops with it."""
        speed = np.convolve(np.minimum(self.cues.speed, 220), np.hanning(9) / np.hanning(9).sum(), "same")
        for kind, (way, level) in AIR.items():
            for one in self.cues.all(kind):
                a, b = one["t"] - 0.1, one["t"] + one["duration"] + 0.35
                n = int((b - a) * SR)
                t = np.arange(n) / SR
                v = np.interp(a + t, np.arange(len(speed)) / self.cues.rate, speed) / 120
                v *= ramp(n, 0.1, 0.35)
                # Slow air is dull, fast air is brighter: from one filter to the next.
                sides = []
                for x in [self.noise(b - a + 0.01)[:n] for _ in range(2)]:
                    dull, bright = band(x, 160, 420), low(band(x, 380, 1500), 2400)
                    mix = np.clip(v, 0, 1)
                    sides.append((dull * (1 - mix) + 0.8 * bright * mix) * np.clip(v, 0, 1.4) ** 1.15)
                share = np.clip((a + t - one["t"]) / one["duration"], 0, 1)
                pan = -one.get("way", -1) * (way[0] + (way[1] - way[0]) * share)
                angle = (pan + 1) * np.pi / 4
                spread = 0.35 + 0.5 * share if kind in WIDE else 0.3
                moving = np.sqrt(2) * sides[0] * np.stack([np.cos(angle), np.sin(angle)])
                wave = (1 - spread) * moving + spread * np.stack(sides)
                self.put(f"air {kind}", a, wave, -29 + level, room=0.3, cue=a)

    # What means something ---------------------------------------------------------------------------

    def fit(self, t, *wanted):
        """The tones of the chord at `t` that are nearest to the wanted ones, no two alike."""
        _, _, bass, voices, _ = self.score.chord(t)
        tones = {p % 12 for p in voices} | ({bass % 12} if bass else set())
        found = []
        for want in wanted:
            free = [p for p in range(want - 6, want + 7) if p % 12 in tones and p not in found]
            found.append(min(free, key=lambda p: abs(p - want)))
        return found

    def chime(self, name, t, wanted, gaps, level, pan=0.0, cue=None):
        pitches = self.fit(t, *wanted)
        for i, (pitch, gap) in enumerate(zip(pitches, gaps, strict=True)):
            self.put(
                name,
                t + gap,
                self.mallet(pitch, soft=0.4),
                level + (1.5 if i == len(pitches) - 1 else 0),
                pan + 0.12 * i,
                0.55,
                cue=(t if cue is None else cue) if i == 0 else t + gap,
                pitches=[pitch],
            )

    def tones(self):
        show = lambda name: self.cues.one("show", name=name)["t"]
        end = self.cues.all("scene")[-1]["t"]
        # A task is done: two tones up. Undone, the same two go back down.
        for one in self.cues.all("finish"):
            if one["t"] < end:
                self.chime("done", one["t"], (81, 86), (0, 0.13), -30, -0.15)
        self.chime("undone", show("control.undone"), (86, 81), (0, 0.15), -31, 0.05)
        # What was written down lands in the list as a task, softer.
        row = self.cues.one("lift", window="tonight", part="row", ease="drop")
        self.chime("made", row["t"] + 0.25, (81, 86), (0, 0.12), -32, 0.05, cue=row["t"] + 0.25)
        # May I? Two tones that stay open. Yes: two that come home.
        light = next(n for n in self.cues.all("night") if n["to"] == 0)
        for name, t in zip(ASKED, (show("browser.ask"), light["t"] + light["duration"]), strict=True):
            self.chime("ask", t, (76, 79), (0, 0.19), -33.5, -0.1)
            self.chime("yes", self.cues.one("press", name=name)["t"] + 0.06, (78, 74), (0, 0.16), -31.5, -0.1)
        self.chime("booked", show("browser.booked"), (81, 86, 90), (0, 0.11, 0.24), -32, 0.1)
        # The last two tasks of the day, on the way to the logo.
        for one, want in zip([f for f in self.cues.all("finish") if f["t"] >= end], (83, 86), strict=True):
            self.chime("done late", one["t"], (want,), (0,), -33, 0.3)
        logo = self.cues.one("logo")["t"]
        n = int(1.2 * SR)
        t = np.arange(n) / SR
        self.put(
            "logo",
            logo,
            np.sin(2 * np.pi * (73.4 * t + 0.35 * (1 - np.exp(-t / 0.05)))) * np.exp(-t / 0.3) * ramp(n, 0.006, 0.3),
            -29,
            room=0.2,
            cue=logo,
        )
        self.chime("logo", logo, (86, 93), (0, 0.05), -30)

    def dusk(self):
        """Night falls as a long breath out, down to a low tone. The light comes back as a chord that opens."""
        for one in self.cues.all("night"):
            t0, long = one["t"], one["duration"]
            if one["to"]:
                n = int((long + 1.4) * SR)
                t = np.arange(n) / SR
                swell = np.interp(t, [0, long * 0.8, long + 1.4], [0, 1, 0]) ** 1.5
                pitch = 440 * 2 ** ((self.fit(t0 + long, 38)[0] - 69) / 12)
                tone = np.sin(2 * np.pi * pitch * t) + 0.3 * np.sin(4 * np.pi * pitch * t)
                breath = low(self.noise(long + 1.41)[:n], 260, 2)
                self.put(
                    "night",
                    t0,
                    (tone + 1.2 * breath / np.abs(breath).max()) * swell * ramp(n, 0.2, 0.6),
                    -29,
                    room=0.4,
                    cue=t0,
                )
            else:
                n = int((long + 1.6) * SR)
                t = np.arange(n) / SR
                swell = np.interp(t, [0, long, long + 1.6], [0, 1, 0]) ** 2
                pitches = self.fit(t0 + long, 74, 81, 86)
                sides = np.stack(
                    [
                        sum(
                            np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * t * (1 + s * 0.0012) + i) / (1 + i)
                            for i, p in enumerate(pitches)
                        )
                        for s in (-1, 1)
                    ]
                )
                self.put("light", t0, sides * swell * ramp(n, 0.2, 0.6), -44, room=0.7, cue=t0, pitches=pitches)
