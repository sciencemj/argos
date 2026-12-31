"""What cues.mjs read from the film."""

import json
from pathlib import Path

import numpy as np


class Cues:
    def __init__(self, lang: str):
        film = json.loads((Path(__file__).parent / f"cues.{lang}.json").read_text())
        self.list, self.end = film["cues"], film["duration"]
        # How far the picture moves, in pixels of the frame per 1/60 s.
        self.speed, self.rate = np.array(film["speed"]), film["rate"]

    def all(self, kind: str, **which) -> list[dict]:
        return [c for c in self.list if c["kind"] == kind and all(c.get(k) == v for k, v in which.items())]

    def one(self, kind: str, **which) -> dict:
        found = self.all(kind, **which)
        if not found:
            raise SystemExit(f"the film has no {kind} {which}: a state or a move has another name now")
        return found[0]
