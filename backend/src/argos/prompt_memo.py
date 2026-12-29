"""What an in-app model already read, kept so that the next call reads only what is new
(the idea of Strata's conversation checkpoints). A tool loop sends the whole prompt on
every step, and the tools and system prompt alone are thousands of tokens.

Copies of the cache are kept, not rewound: hybrid models (Qwen3.5) and sliding windows
(Gemma) cannot drop tokens from a cache. dotori's engine can go back to a mark (`state_for`)."""

from collections.abc import Callable, Collection
from copy import deepcopy
from typing import Any

MIN_TOKENS = 1024  # shorter prompts (router, titles) are not worth the memory
TAIL = 8  # the last tokens open the answer; a later prompt renders that turn differently


def common_prefix(a: list[int], b: list[int]) -> int:
    pairs = enumerate(zip(a, b, strict=False))
    return next((i for i, (x, y) in pairs if x != y), min(len(a), len(b)))


class PromptMemo:
    """At most two copies for one model: the end of the tools and system prompt (`root`,
    shared by every conversation) and the end of the last prompt. For dotori's engine marks in
    one text, and so more of them."""

    def __init__(self) -> None:
        self.model_id: str | None = None
        self.kept: list[tuple[list[int], object]] = []  # (tokens read, cache holding them)
        self.text: Any = None  # dotori's state, if what is kept are marks in it

    def cache_for[C](
        self,
        model_id: str,
        tokens: list[int],
        root: int,
        new_cache: Callable[[], C],
        feed: Callable[[C, list[int]], None],
    ) -> tuple[C, int]:
        """A cache holding tokens[:n], and n < len(tokens); the caller reads the rest."""
        old: dict[int, C] = {}
        if model_id == self.model_id:
            for read, cache in self.kept:
                if len(read) < len(tokens) and tokens[: len(read)] == read:
                    old[len(read)] = cache  # pyright: ignore[reportArgumentType]
        n = max(old, default=0)
        cache = deepcopy(old[n]) if n else new_cache()
        if len(tokens) < MIN_TOKENS:
            return cache, n
        kept: list[tuple[list[int], object]] = []
        for point in sorted({root, len(tokens) - TAIL}):
            if point in old:
                kept.append((tokens[:point], old[point]))
            elif n < point < len(tokens):
                feed(cache, tokens[n:point])
                n = point
                kept.append((tokens[:point], deepcopy(cache)))
        self.model_id, self.kept, self.text = model_id, kept, None
        return cache, n

    def state_for(
        self,
        model_id: str,
        tokens: list[Any],
        points: Collection[int],
        new_state: Callable[[], Any],
        feed: Callable[[Any, list[Any]], None],
    ) -> tuple[Any, int]:
        """The same with a state of dotori's engine, for the caller to `lend`. It is one text for
        all `points`: a mark holds only the small memories that cannot be undone (64 MB), and
        `back` drops the keys and values behind it. A copy of these would take 0.37 GB for each
        point at 32,000 tokens."""
        same = model_id == self.model_id and self.text is not None
        old = [k for k in self.kept if same and len(k[0]) < len(tokens)]
        old = [k for k in old if tokens[: len(k[0])] == k[0]]
        if not old and len(tokens) < MIN_TOKENS:
            return new_state(), 0
        state: Any = self.text if old else new_state()
        n = 0
        if old:
            read, mark = max(old, key=lambda k: len(k[0]))
            state.back(mark)
            n = len(read)
        self.model_id, self.text, self.kept = model_id, state, old
        for point in sorted(p for p in points if n < p < len(tokens)):
            feed(state, tokens[n:point])  # ended early, what was marked before still holds
            n = point
            self.kept.append((tokens[:n], state.mark()))
        self.kept = [k for k in self.kept if len(k[0]) in points]
        return state, n

    def clear(self) -> None:
        self.model_id, self.kept, self.text = None, [], None
