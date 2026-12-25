"""The Qwen4 engine as the in-app runtime drives it, on the tiny model of test_qwen4.py (which
also goes to the engine's own repository; this file does not)."""

# On Linux, where CI checks the types too, MLX and numpy are not installed.
# pyright: reportMissingImports=false

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from test_qwen4 import mx, np, tiny

from argos import qwen4_engine, runtime


def test_mlx_lm_gets_the_same_words_from_it_in_any_thread(tmp_path: Path):
    """As in the app: each call may come in another thread, and goes on from a copy."""
    generate_step = pytest.importorskip("mlx_lm.generate").generate_step
    tiny(tmp_path)
    text = np.random.default_rng(2).integers(1, 256, 60).tolist()

    def elsewhere(work: Callable[[], Any]) -> Any:
        with ThreadPoolExecutor(1) as thread:
            return thread.submit(work).result()

    def load() -> Any:
        return qwen4_engine.Engine(tmp_path, pool_gb=0.001)

    engine = elsewhere(load)
    model = runtime._SsdModel(engine)  # pyright: ignore[reportPrivateUsage]

    def begin() -> Any:
        cache = model.make_cache()
        model(mx.array(text[:40])[None], cache=cache)
        mx.eval([layer.state for layer in cache])
        return cache

    def go_on() -> list[int]:
        steps = generate_step(mx.array(text[40:]), model, prompt_cache=deepcopy(read), max_tokens=9)
        return [int(token) for token, _ in steps]

    read = elsewhere(begin)

    def directly() -> list[int]:
        state = engine.state()
        for piece in (text[:40], text[40:-1]):  # in the same pieces: the same rounding
            engine.read(piece, state, answer=False)
        # `pick`: from the log-probabilities like mlx-lm, whose rounding makes ties
        likeliest = partial(mx.argmax, axis=-1)
        return list(engine.stream(text[-1:], state, count=9, pick=likeliest))

    engine.ends = set[int]()
    words = elsewhere(directly)
    assert elsewhere(go_on) == words and elsewhere(go_on) == words
    engine.close()
    model.engine = elsewhere(load)  # another model was in between: what was read is still good
    assert elsewhere(go_on) == words
    model.engine.close()
