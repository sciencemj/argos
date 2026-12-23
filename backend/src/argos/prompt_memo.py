"""What an in-app model already read, kept so that the next call reads only what is new
(the idea of Strata's conversation checkpoints). A tool loop sends the whole prompt on
every step, and the tools and system prompt alone are thousands of tokens.

Copies of the cache are kept, not rewound: hybrid models (Qwen3.5) and sliding windows
(Gemma) cannot drop tokens from a cache."""

from collections.abc import Callable
from copy import deepcopy

MIN_TOKENS = 1024  # shorter prompts (router, titles) are not worth the memory
TAIL = 8  # the last tokens open the answer; a later prompt renders that turn differently


def common_prefix(a: list[int], b: list[int]) -> int:
    pairs = enumerate(zip(a, b, strict=False))
    return next((i for i, (x, y) in pairs if x != y), min(len(a), len(b)))


class PromptMemo:
    """At most two copies for one model: the end of the tools and system prompt (`root`,
    shared by every conversation) and the end of the last prompt."""

    def __init__(self) -> None:
        self.model_id: str | None = None
        self.kept: list[tuple[list[int], object]] = []  # (tokens read, cache holding them)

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
        self.model_id, self.kept = model_id, kept
        return cache, n

    def clear(self) -> None:
        self.model_id, self.kept = None, []
