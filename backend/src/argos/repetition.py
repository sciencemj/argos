"""Whether a text being written has got stuck in a loop: the same block, letter for letter,
over and over at its end. A list whose number changes or rows that are only alike are none."""

import re

PROBE = 24  # characters looked up in what came before, to find how far back the block repeats
MAX_BLOCK = 1000
TIMES = 5
PROSE = 1000  # characters of nothing but repeats
# Blank table rows, zeros, cells of a board: code and forms repeat for good reasons.
MARKUP = 8000
_CODE = re.compile(r'</?[a-zA-Z][^<>\n]*>|"\s*:|[{};]')
_ENDS = ".,!?…:;\"'”’)"
_FENCE = re.compile(r"^\s*(?:```|~~~)", re.M)


def _is_markup(text: str, block: str) -> bool:
    signs = re.sub(r"[\s*_]", "", block)  # but for bold and italic marks
    return (
        2 * sum(c.isalpha() for c in signs) < len(signs)
        or _CODE.search(block) is not None
        or len(_FENCE.findall(text)) % 2 == 1  # inside a code block
    )


def looped(text: str) -> int | None:
    """If `text` ends in a loop, where the first round of it ends; cheap enough per token."""
    at = text.rfind(text[-PROBE:], -(MAX_BLOCK + PROBE), -1)
    if at < 0 or len(text) < PROSE:
        return None
    size = len(text) - PROBE - at

    def repeats(length: int) -> bool:
        length = max(length, TIMES * size)
        return len(text) >= length and text[-length:-size] == text[size - length :]

    if not repeats(PROSE) or (_is_markup(text, text[-2 * size :]) and not repeats(MARKUP)):
        return None
    start = len(text) - max(PROSE, TIMES * size)
    while start and text[start - 1] == text[start - 1 + size]:
        start -= 1
    end, limit = start + size, min(start + 2 * size, len(text))
    # What came before the loop may have ended like a round of it: "…다.\n" once more.
    while end < limit and (text[end].isspace() or text[end] in _ENDS):
        end += 1
    return end
