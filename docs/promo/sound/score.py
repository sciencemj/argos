"""The music: what is played, in beats from the start of each scene. Who plays it is in play.py.

D major. The motif is A D E F#, four notes that climb the way the day's line is drawn. It opens the film, comes back
in the chat, with the source of an answer, with the 35B model, in minor when the space is private, and leads to the logo.
Where the film has a sound of its own with a pitch (a task done, a question, an answer) the melody leaves it the room."""

import re
from bisect import bisect_right
from dataclasses import dataclass, field

import numpy as np
from scipy.interpolate import PchipInterpolator

NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def midi(name: str) -> int:
    letter, sharp, octave = re.fullmatch(r"([A-G])([#b]?)(\d)", name).groups()
    return NAMES[letter] + {"#": 1, "b": -1, "": 0}[sharp] + 12 * (int(octave) + 1)


@dataclass
class Scene:
    name: str
    chords: str  # "beat: bass | the voices of the pad"
    tune: str = ""  # "beat note length loudness"
    pulse: str = ""  # "from-to step": where the light broken chords go, and how often; "from-" is to the scene's end
    level: float = 0.7
    wide: bool = True  # the chord's last voice but one an octave lower: open, with air between the tones
    pins: list = field(default_factory=list)  # (beat, a cue it falls on)
    pace: float = 85  # beats a minute, about: a scene has as many whole beats as come nearest
    breath: float = 0  # beats of silence before what follows


SCENES = [
    Scene(
        "intro",
        "0: - | A3 D4 E4 F#4",
        ".25 A4 3.6 .5, .75 D5 3 .55, 1.25 E5 2.6 .55, 1.75 F#5 2.2 .65",
        level=0.4,
        wide=False,
        pace=80,
    ),
    Scene(
        "today",
        "0: D2 | A3 C#4 E4 F#4; 4: B1 | A3 D4 E4 F#4; 6: G2 | A3 B3 D4 F#4",
        ".5 F#5 1 .6, 1.5 E5 .5 .5, 2 A4 1.5 .55, 3.5 B4 .5 .5, 4 E5 1 .6, 5 F#5 1 .65, 7.25 B4 .75 .45",
        "2- 1",
    ),
    Scene(
        "chat",
        "0: E2 | G3 B3 D4 E4; 3: A2 | G3 B3 D4 E4; 5: F#2 | A3 D4 E4 F#4; 9: G2 | A3 B3 D4 F#4; 12: E2 | G3 B3 D4 F#4; 15: A2 | G3 B3 D4 E4; 18: B2 | A3 D4 E4 F#4",
        ".5 B4 .5 .5, 1 D5 .5 .55, 1.5 G5 1.5 .55, 3 E5 2 .6, 9.5 A4 .5 .5, 10 D5 .5 .55, 10.5 E5 .5 .6, 11 F#5 1 .7,"
        "12 E5 1 .55, 13 D5 .5 .5, 13.5 B4 1.5 .55, 16.5 D5 .5 .5, 17 E5 1 .6, 18.5 F#5 .5 .6, 19 E5 .5 .5, 19.5 D5 1.5 .55",
        "0-5 1, 5- .5",
        0.78,
        [
            (5, ("type", {"name": "chat.typed"}, -0.55)),
            (9, ("show", {"name": "chat.loading"})),
            (15, ("box", {})),
        ],
    ),
    Scene(
        "browser",
        "0: G2 | A3 B3 C#4 F#4; 3: E2 | G3 B3 D4 E4; 6: C3 | G3 B3 D4 E4; 10: B2 | A3 B3 D4 F#4",
        "0 B4 1 .55, 1 C#5 .5 .55, 1.5 F#5 1.5 .65, 3 E5 1 .55, 4 G5 1 .6, 5 F#5 .5 .55, 5.5 D5 .5 .5, 7 E5 .5 .5, 7.5 G5 .5 .55, 8 B5 2 .55,"
        "11 F#5 .5 .5, 11.5 D5 2 .5",
        "0- .5",
        0.8,
        [(6, ("through", {}))],
    ),
    # The pulse holds its breath from the question to the answer.
    Scene(
        "booking",
        "0: G2 | B3 D4 E4 A4; 4: A2 | A3 D4 E4 G4; 8: D2 | A3 D4 E4 F#4",
        "0 D5 1 .55, 1 B4 1 .5, 2 A4 .5 .5, 2.5 B4 1.5 .55, 4 D5 1.25 .5, 10.75 F#5 .5 .5, 11.25 E5 .75 .5",
        "0-5 .5, 8- .5",
        0.75,
        [(8, ("press", {"name": "browser.ask"}))],
    ),
    Scene(
        "files",
        "0: B1 | A3 B3 D4 F#4; 4: F#2 | A3 C#4 E4 F#4; 8: G2 | A3 B3 D4 F#4",
        ".5 D5 .5 .55, 1 C#5 .5 .5, 1.5 A4 1 .5, 2.5 B4 .5 .5, 3 F#5 1 .6, 5 E5 .75 .5, 5.75 C#5 1.75 .5,"
        "8 D5 1 .55, 9.5 A4 .5 .55, 10 D5 .5 .6, 10.5 E5 .5 .6, 11 F#5 1 .7",
        "1- .5",
        0.75,
    ),
    # The large one: the lowest bass, and the tune an octave down.
    Scene(
        "model",
        "0: E2 | G3 B3 D4 E4; 4: A1 | G3 B3 D4 F#4; 8: F#2 | A3 D4 E4 F#4; 12: F#2 | A3 C#4 E4 F#4",
        "1 G4 1 .6, 2 B4 1 .6, 3 E5 1 .65, 4 F#5 2 .7, 6 E5 1 .6, 7 D5 1 .55, 8.5 A4 .5 .55, 9 D5 .5 .6, 9.5 E5 .5 .6, 10 F#5 2 .7, 13 E5 .5 .45, 13.5 C#5 1.5 .5",
        "0-4 1, 4- .5",
        0.88,
    ),
    Scene(
        "private",
        "0: B1 | F#3 A3 B3 D4; 4: G1 | F#3 A3 B3 D4; 8: G1 | G3 Bb3 D4 E4",
        ".75 F#4 1 .55, 1.75 B4 .75 .55, 2.5 C#5 .5 .5, 3 D5 1.75 .6, 5 B4 1 .5, 6 A4 1 .5, 7 F#4 1.5 .45, 8.75 G4 .5 .45, 9.25 Bb4 .75 .5, 10 D5 1 .5",
        level=0.68,
        wide=False,
        pace=80,
    ),
    Scene(
        "control",
        "0: A1 | G3 B3 D4 E4; 2: F#2 | A3 D4 E4 A4; 6: G2 | A3 B3 D4 F#4; 9: E2 | G3 B3 D4 E4",
        "3.5 D5 .5 .5, 4 E5 .75 .55, 7.25 B4 .5 .5, 7.75 D5 .5 .55, 8.25 F#5 1 .6, 10.75 G5 .5 .5, 11.25 F#5 .75 .5",
        "2- .5",
        0.78,
    ),
    Scene(
        "quick",
        "0: B1 | A3 D4 E4 F#4; 4: G2 | A3 B3 D4 F#4",
        ".5 D5 .5 .55, 1 F#5 1.5 .6, 6 B4 .5 .5, 6.5 D5 .5 .5",
        "0- .5",
        0.75,
    ),
    Scene(
        "links",
        "0: F#2 | A3 D4 E4 A4; 4: E2 | G3 B3 D4 E4",
        ".5 A4 .5 .6, 1 D5 .5 .65, 1.5 E5 .5 .65, 2 F#5 1.5 .75, 3.5 A5 .5 .6, 4 G5 1 .65, 5 F#5 .5 .6, 5.5 E5 .5 .55",
        "0- .5",
        0.88,
        pace=78,  # it broadens towards the end
    ),
    # It gets slower and waits. With the logo it is at home, and what is left rings.
    Scene("outro", "0: A1 | G3 B3 D4 E4", "0 D5 .5 .6, .5 E5 .5 .55, 1 B4 2 .55", level=0.85, pace=78, breath=0.6),
    Scene(
        "logo",
        "0: D2 | A3 D4 E4 F#4 A4",
        "0 F#5 4 .7, .75 A4 3 .35, 1.25 D5 3 .4, 1.75 E5 3 .36, 2.5 A5 2.5 .3",
        level=0.85,
    ),
]


@dataclass
class Note:
    t: float
    length: float  # both in seconds
    pitch: int
    loud: float


class Score:
    """The scenes laid over the times of a film: `cues` is what cues.mjs wrote."""

    def __init__(self, cues):
        self.scenes = [one["t"] for one in [*cues.all("scene"), cues.one("logo")]]  # the logo is one of its own here
        if len(self.scenes) != len(SCENES):
            raise SystemExit(
                f"{len(self.scenes)} scenes in the film, {len(SCENES)} in the music: change SCENES in score.py"
            )
        beat, self.starts, self.beats, knots = 0, [], [], []
        for scene, start, after in zip(SCENES, self.scenes, [*self.scenes[1:], None], strict=True):
            self.starts.append(beat)
            knots.append((beat, start))
            for at, (kind, which, *later) in scene.pins:
                knots.append((beat + at, cues.one(kind, **which)["t"] + sum(later)))
            pinned, t = knots[-1]
            left = max(1, round((after - t) * scene.pace / 60)) if after else 99  # the last one rings out
            self.beats.append(pinned - beat + left)
            beat = pinned + left
        self.end = cues.end
        last, home = knots[-1]
        knots.append((last + 5, home + 4.2))  # past the logo it goes on at that pace
        beats, times = map(np.array, zip(*knots, strict=True))
        self.time = PchipInterpolator(beats, times)
        # The tempo gives a little so that every scene has whole beats. More than a little is another scene: count again.
        self.tempo = [
            (60 * (b - a) / (v - u), a) for a, b, u, v in zip(beats, beats[1:], times, times[1:], strict=False)
        ]
        for bpm, at in self.tempo:
            if not 68 < bpm < 98:
                name = SCENES[bisect_right(self.starts, at) - 1].name
                raise SystemExit(f"{bpm:.0f} beats a minute in {name}: change its pace or pins in score.py")
        self.chords = self._chords()

    def _chords(self):
        """(time, end, bass or None, voices, level) of every chord."""
        found, self.sung = [], []
        for scene, start, beats in zip(SCENES, self.starts, self.beats, strict=True):
            sung = beats - scene.breath
            for chord in scene.chords.split(";"):
                at, bass, voices = re.fullmatch(r"\s*([\d.]+): (\S+) \|(.*)", chord).groups()
                if float(at) > beats - 2:  # the scene would be over before it has sounded: neither it nor its tune
                    sung = float(at)
                    break
                voices = [midi(v) for v in voices.split()]
                if scene.wide and voices:
                    voices = sorted([*voices[:-2], voices[-2] - 12, voices[-1]])
                found.append((start + float(at), None if bass == "-" else midi(bass), voices, scene.level))
            self.sung.append(sung)
            if scene.breath:
                found.append((start + beats - scene.breath, None, [], 0))
        ends = [float(self.time(b[0])) for b in found[1:]] + [self.end]
        return [
            (float(self.time(beat)), end, bass, voices, level)
            for (beat, bass, voices, level), end in zip(found, ends, strict=True)
        ]

    def chord(self, t: float):
        return self.chords[max(0, bisect_right([c[0] for c in self.chords], t + 0.02) - 1)]

    def tune(self) -> list[Note]:
        notes = []
        for scene, start, sung in zip(SCENES, self.starts, self.sung, strict=True):
            for one in filter(None, (part.strip() for part in scene.tune.split(","))):
                at, name, length, loud = one.split()
                if float(at) >= sung:
                    continue
                a, b = (float(self.time(start + float(v))) for v in (at, min(sung, float(at) + float(length))))
                notes.append(Note(a, min(b, self.end) - a, midi(name), float(loud) * (0.35 + 0.8 * scene.level)))
        return notes

    def pulse(self) -> list[Note]:
        """Broken chords: up through the voices and back, the first of a bar a little firmer, now and then one left out."""
        notes, rng = [], np.random.default_rng(12)
        order = [0, 2, 1, 3, 2, 1, 3, 1]
        for scene, start, beats in zip(SCENES, self.starts, self.beats, strict=True):
            for one in filter(None, (part.strip() for part in scene.pulse.split(","))):
                span, step = one.split()
                first, last = (float(v or beats) for v in span.split("-"))
                step = float(step)
                for i, at in enumerate(np.arange(first, last - 1e-6, step)):
                    weak = (at % 2) / step % 2 == 1
                    if weak and rng.random() < 0.16:
                        continue
                    t = float(self.time(start + at))
                    voices = self.chord(t)[3]
                    pitch = voices[order[i % len(order)] % len(voices)]
                    swell = 0.85 + 0.15 * np.sin(np.pi * (at - first) / (last - first))
                    loud = (0.62 if at % 4 == 0 else 0.42 if weak else 0.5) * swell * (0.35 + 0.8 * scene.level)
                    notes.append(Note(t, step * 0.75, pitch, loud))
        return notes

    def held(self):
        """The pad's voices as (start, end, pitch, level): a tone that two chords share is held over, but not for ever."""
        lines = []
        open_ = {}
        for start, end, _, voices, level in self.chords:
            for pitch in list(open_):
                if pitch not in voices or end - open_[pitch][0] > 7:
                    lines.append(open_.pop(pitch))
            for pitch in voices:
                if pitch in open_:
                    open_[pitch][1] = end
                else:
                    open_[pitch] = [start, end, pitch, level]
        return sorted(lines + list(open_.values()))
