"""Keeping what a local model already read, so the next step reads only what is new."""

from argos.prompt_memo import MIN_TOKENS, TAIL, PromptMemo, common_prefix

ROOT = 1000  # tools and system prompt
FIRST = list(range(MIN_TOKENS + 500))


def read(memo: PromptMemo, tokens: list[int], model: str = "m") -> tuple[list[int], int]:
    """Runs one call with a list as the cache; returns (tokens in it, how many were fed now)."""
    fed = 0

    def feed(cache: list[int], part: list[int]) -> None:
        nonlocal fed
        fed += len(part)
        cache.extend(part)

    cache, n = memo.cache_for(model, tokens, ROOT, list[int], feed)
    assert cache == tokens[:n]  # exactly the prompt's start; the rest is left to generate
    assert n < len(tokens)
    return cache, fed


def test_the_next_step_reads_only_what_is_new() -> None:
    memo = PromptMemo()
    assert read(memo, FIRST)[1] == len(FIRST) - TAIL
    grown = FIRST + list(range(9000, 9300))
    assert read(memo, grown)[1] == len(grown) - len(FIRST)


def test_a_different_conversation_still_reuses_tools_and_system_prompt() -> None:
    memo = PromptMemo()
    read(memo, FIRST)
    other = FIRST[:ROOT] + list(range(7000, 7600))
    assert read(memo, other)[1] == len(other) - TAIL - ROOT
    # and the one before it left no trace in what is kept
    assert read(memo, other + [1] * 20)[1] == 20


def test_a_short_prompt_of_another_model_keeps_the_chat_cache() -> None:
    memo = PromptMemo()
    read(memo, FIRST)
    assert read(memo, [1, 2, 3], model="router") == ([], 0)
    assert read(memo, FIRST + [5] * 50)[1] == 50 + 0
    memo.clear()
    assert read(memo, FIRST)[1] == len(FIRST) - TAIL


def test_common_prefix() -> None:
    assert common_prefix([1, 2, 3], [1, 2, 4]) == 2
    assert common_prefix([1], [1, 2]) == 1
