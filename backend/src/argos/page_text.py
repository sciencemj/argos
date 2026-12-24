"""A web page as short text for the model: Playwright's aria snapshot without link
addresses, cursor marks and empty structure, cut to the main content, and searchable."""

import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

# What one page may take of a tool result, counted as it is sent (JSON). Measured on
# 2026-12-24: the main content of a Yahoo analysis page is under 9,000.
MAX_PAGE_CHARS = 12_000
MAX_FIND_CHARS = 8_000
MAX_SECTION = 4_000  # a longer section shows only the parts around the words
MIN_MAIN = 200  # a main region with less text than this is not the page's content
AROUND = 6  # lines kept on each side of a match in a long section

_ITEM = re.compile(
    r'^(?P<role>[\w/-]+)(?: (?P<name>"(?:[^"\\]|\\.)*"))?(?P<marks>(?: \[[^\]]*\])*)'
    r"(?::(?: (?P<value>.*))?)?$"
)
_IMAGE = re.compile(r"\(image: ([^)]*)\)")
_QUOTED = re.compile(r"^'(?P<key>(?:[^']|'')*)'(?P<rest>:.*)?$")
_CONTROLS = frozenset(
    "button checkbox combobox link listbox menuitem menuitemcheckbox menuitemradio option "
    "radio searchbox slider spinbutton switch tab textbox treeitem".split()
)
_LANDMARKS = frozenset(
    "alertdialog banner complementary contentinfo dialog form iframe main navigation region "
    "search".split()
)
# Written on one line with everything in them.
_LINES = frozenset("paragraph listitem row heading caption option".split())
_CELLS = frozenset("cell gridcell columnheader rowheader".split())
_BLOCKS = _LANDMARKS | {"table", "grid", "list", "heading", "row", "paragraph", "listitem"}
# Outside the main content, but needed to use the page.
_ALSO = frozenset(("alert", "alertdialog", "dialog", "search", "searchbox"))
_FIELDS = frozenset(("searchbox", "textbox", "combobox"))
_SEARCH = re.compile(r"검색|\bsearch\b", re.IGNORECASE)
_SKIP = re.compile(r"바로 ?가기|건너뛰기|\bskip\b", re.IGNORECASE)  # links down the same page


@dataclass
class Node:
    role: str
    name: str = ""
    marks: list[str] = field(default_factory=list[str])  # state, as in [checked]
    ref: str = ""
    text: str = ""
    children: list["Node"] = field(default_factory=list["Node"])


@dataclass
class Line:
    text: str
    section: int
    table: int = 0  # which table it is in; 0: none


@dataclass
class Page:
    lines: list[Line]
    paths: list[list[str]]  # per section: the headings it is under


def _plain(value: str) -> str:
    if value[:1] == '"' and value[-1:] == '"' and len(value) > 1:
        try:
            value = str(json.loads(value))
        except ValueError:
            value = value[1:-1]
    elif value[:1] == "'" and value[-1:] == "'" and len(value) > 1:
        value = value[1:-1].replace("''", "'")
    return " ".join(value.split())


def parse(snapshot: str) -> Node:
    root = Node("document")
    path: list[tuple[int, Node]] = [(-1, root)]
    for raw in snapshot.splitlines():
        body = raw.lstrip(" ")
        depth = len(raw) - len(body)
        if not body.startswith("- "):  # the rest of a longer text
            path[-1][1].text = f"{path[-1][1].text} {body}".strip()
            continue
        body = body[2:]
        if quoted := _QUOTED.match(body):
            body = quoted["key"].replace("''", "'") + (quoted["rest"] or "")
        if found := _ITEM.match(body):
            name, text = _plain(found["name"] or ""), _plain(found["value"] or "")
            node = Node(found["role"], name, text=text)
            for mark in re.findall(r"\[([^\]]*)\]", found["marks"]):
                if mark.startswith("ref="):
                    node.ref = mark[4:]
                elif mark == "cursor=pointer":
                    node.marks.insert(0, mark)
                elif mark != "active":
                    node.marks.append(mark)
        else:
            node = Node("text", text=_plain(body))
        while path[-1][0] >= depth:
            path.pop()
        if node.role not in ("/url", "/baseURI"):
            path[-1][1].children.append(node)
        path.append((depth, node))
    return root


def _pressable(node: Node) -> bool:
    return node.role in _CONTROLS or "cursor=pointer" in node.marks


def _walk(node: Node) -> Iterable[Node]:
    yield node
    for child in node.children:
        yield from _walk(child)


def _label(node: Node) -> str:
    """One element on one line: its role, name, state and, where it can be used, its ref."""
    marks = [m for m in node.marks if m != "cursor=pointer"]
    if node.ref and (_pressable(node) or node.role == "heading"):
        marks.append(f"ref={node.ref}")
    parts = [node.role if node.role != "generic" else "box"]
    if node.name:
        parts.append(f'"{node.name}"')
    return " ".join(parts + [f"[{m}]" for m in marks])


def _inline(node: Node) -> str:
    """Everything in an element, on one line. Empty when it says nothing."""
    if node.role in ("text", "/placeholder"):
        return node.text
    said = " ".join(t for t in (node.text, *map(_inline, node.children)) if t)
    controls = any(_pressable(n) for c in node.children for n in _walk(c))
    if not _pressable(node):
        if node.role == "img":
            return f"(image: {node.name})" if node.name else said
        if node.role in _CELLS and node.name and not controls:
            return node.name
        return said or node.name
    if not controls:
        bare = _IMAGE.sub(r"\1", said)
        if not node.name:  # what is in it names it
            node, said = Node(node.role, bare, node.marks, node.ref), ""
        elif set(bare.split()) <= set(node.name.split()):
            said = ""
    return " ".join(t for t in (_label(node), said) if t)


def _said(node: Node) -> str:
    """Plain text pieces as one text. Single characters side by side are one number."""
    pieces = [t for t in (node.text, *map(_said, node.children)) if t]
    return ("" if len(pieces) > 2 and all(len(p) == 1 for p in pieces) else " ").join(pieces)


class _Writer:
    def __init__(self) -> None:
        self.page = Page([], [[]])
        self.tables = 0

    def section(self, path: list[str]) -> None:
        if self.page.lines and self.page.lines[-1].section == len(self.page.paths) - 1:
            self.page.paths.append(path)
        else:
            self.page.paths[-1] = path

    def line(self, depth: int, text: str, table: int = 0) -> None:
        self.page.lines.append(Line(" " * depth + text, len(self.page.paths) - 1, table))

    def write(self, node: Node, depth: int, table: int = 0) -> None:
        role = node.role
        if role == "heading":
            level = next((m for m in node.marks if m.startswith("level=")), "level=2")
            size = int(level[6:]) if level[6:].isdigit() else 2
            kept = [h for h in self.page.paths[-1] if _level(h) < size]
            title = node.name or _inline(node)
            if title:
                self.section([*kept, "#" * size + " " + title])
                ref = f" [ref={node.ref}]" if node.ref else ""
                self.line(depth, f"{'#' * size} {title}{ref}", table)
            extra = [c for c in node.children if any(_pressable(n) for n in _walk(c))]
            for child in extra:
                self.write(child, depth, table)
            return
        if role in ("table", "grid"):
            if not table:  # a table inside another (page layout) belongs to the outer one
                self.tables += 1
                table = self.tables
            self.block(node, depth, table)
            return
        nested = any(n.role in _BLOCKS for c in node.children for n in _walk(c))
        if role == "row" and not nested:
            cells = [_inline(c) for c in node.children]
            if any(cells):
                self.line(depth, "| " + " | ".join(cells), table)
            return
        if (role in _LINES or role == "text" or _pressable(node)) and not nested:
            if text := _inline(node):
                self.line(depth, f"- {text}" if role == "listitem" else text, table)
            return
        controls = any(_pressable(n) for n in _walk(node))
        if role == "generic" and not node.name and not nested and not controls:
            # A price drawn digit by digit, a label and its value: one line.
            joined = re.sub(r"(?<=\d) (?=\.\d)", "", _said(node))
            if len(joined) <= 200 and all(n.role in ("generic", "text") for n in _walk(node)):
                if joined:
                    self.line(depth, joined, table)
                return
        if role == "img" or not node.children:
            if text := _inline(node):
                self.line(depth, text, table)
            return
        self.block(node, depth, table)

    def block(self, node: Node, depth: int, table: int) -> None:
        """An element with others in it: a line of its own only when it says something."""
        landmark = node.role in _LANDMARKS
        before = self.page.paths[-1]
        if landmark:
            self.section([*before, node.name] if node.name else before)
        start = len(self.page.lines)
        if landmark or node.name or _pressable(node):
            self.line(depth, _label(node) + ":", table)
        shown = len(self.page.lines) > start
        if node.text:
            self.line(depth + shown, node.text, table)
        for child in node.children:
            self.write(child, depth + shown, table)
        if shown and len(self.page.lines) == start + 1 and not _pressable(node):
            self.page.lines.pop()  # nothing in it
        if landmark:
            self.section(before)


def _level(heading: str) -> int:
    marks = len(heading) - len(heading.lstrip("#"))
    return marks if marks and heading[marks : marks + 1] == " " else 0  # 0: a named region


def _written(nodes: Iterable[Node]) -> Page:
    writer = _Writer()
    for node in nodes:
        writer.write(node, 0)
    return writer.page


def _outside(node: Node, main: Node) -> Iterable[Node]:
    for child in node.children:
        if child is main:
            continue
        if child.role in _ALSO:
            yield child
        elif child.role != "iframe":
            yield from _outside(child, main)


def _mains(node: Node) -> Iterable[Node]:
    for child in node.children:
        if child.role == "main":
            yield child
        elif child.role != "iframe":  # an embedded page's main is not this page's
            yield from _mains(child)


def _searches(node: Node, inside: bool = False) -> Iterable[Node]:
    """What the page is searched with: a field, or a link or button that opens one."""
    for child in node.children:
        role, name = child.role, child.name or _said(child)
        if role == "iframe":
            continue
        if child.ref and (
            role == "searchbox"
            or (role in _FIELDS and (inside or _SEARCH.search(name)))
            or (
                role in ("link", "button")
                and len(name) <= 30  # not a headline
                and _SEARCH.search(name)
                and not _SKIP.search(name)
            )
        ):
            yield child
        yield from _searches(child, inside or role == "search")


def _search(root: Node, main: Node | None) -> Node | None:
    """The page's own search: what is outside its main content first, a field before what
    opens one."""
    within = {id(n) for n in _walk(main)} if main else set[int]()
    found = sorted(_searches(root), key=lambda n: (id(n) in within, n.role not in _FIELDS))
    return found[0] if found else None


def _size(page: Page) -> int:
    return sum(len(line.text) for line in page.lines)


def read(snapshot: str, whole: bool = False) -> tuple[Page, bool]:
    """The page's lines, and whether they are the whole page: its main content (with any
    dialog and search box) unless `whole` is asked for or it has no usable main region.
    Unless `whole` is asked for, the page's own search comes first."""
    root = parse(snapshot)
    if whole:
        return _written(root.children), True
    page, main = _view(root)
    if search := _search(root, main):
        page.lines.insert(0, Line(f"This page's search: {_label(search)}", 0))
    return page, main is None


def _view(root: Node) -> tuple[Page, Node | None]:
    """The main content and what it is the content of. None: the whole page."""
    pages = [(_written([m]), m) for m in _mains(root)]
    if pages:
        page, main = max(pages, key=lambda p: _size(p[0]))
        if _size(page) >= MIN_MAIN:
            return _written([*_outside(root, main), main]), main
    return _written(root.children), None


def sent(text: str) -> int:
    """How long a text is inside a tool result."""
    return len(json.dumps(text, ensure_ascii=False)) - 2


def cut(lines: Iterable[str], limit: int) -> tuple[str, bool]:
    """The lines that fit, never half of one (but the first), and whether any did not."""
    kept: list[str] = []
    left = limit
    for line in lines:
        left -= sent(line) + 2
        if left < 0:
            if not kept:
                kept.append(line[: limit // 2])
            return "\n".join(kept), True
        kept.append(line)
    return "\n".join(kept), False


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


@dataclass
class Found:
    text: str  # empty: none of the words are on the page
    missing: list[str]  # words that are nowhere on the page
    together: bool  # some part of the page has every word that was found
    more: int  # matching parts that did not fit


def find(snapshot: str, words: str, limit: int = MAX_FIND_CHARS) -> Found:
    """The parts of the whole page that have the words, best first: a whole section or
    table with the headings it is under, or, in a long one, the lines around each match."""
    page, _ = read(snapshot, whole=True)
    phrase = " ".join(_fold(words).split())
    terms = list(dict.fromkeys(phrase.split()))
    folded = [_fold(line.text) for line in page.lines]
    everything = "\n".join(folded)
    missing = [t for t in terms if t not in everything]
    terms = [t for t in terms if t not in missing]
    if not terms:
        return Found("", missing, False, 0)
    sections: dict[int, list[int]] = {}
    for i, line in enumerate(page.lines):
        sections.setdefault(line.section, []).append(i)

    def score(rows: list[int]) -> tuple[int, bool, bool, int, int]:
        body = "\n".join(folded[i] for i in rows)
        path = _fold(" ".join(page.paths[page.lines[rows[0]].section]))
        # Every word on one line (a table row, a heading) beats words spread around.
        line = max(sum(t in folded[i] for t in terms) for i in rows)
        have = sum(t in body or t in path for t in terms) if line else 0
        return have, phrase in path, phrase in body, line, -rows[0]

    ranked = sorted(((score(r), r) for r in sections.values()), reverse=True)
    best = ranked[0][0][0]
    ranked = [(s, r) for s, r in ranked if s[0] == best]
    parts: list[str] = []
    left = limit
    for n, (_, rows) in enumerate(ranked):
        body = _part(page, folded, rows, terms, min(left, MAX_SECTION))
        left -= sent(body) + 4
        if left < 0 and parts:
            return Found("\n\n".join(parts), missing, best == len(terms), len(ranked) - n)
        parts.append(body)
    return Found("\n\n".join(parts), missing, best == len(terms), 0)


def _part(page: Page, folded: list[str], rows: list[int], terms: list[str], limit: int) -> str:
    path = page.paths[page.lines[rows[0]].section]
    under = [h.lstrip("# ") for h in path]
    head = [f"In: {' > '.join(under)}"[:300]] if under else []
    whole, over = cut([*head, *(page.lines[i].text for i in rows)], limit)
    if not over:
        return whole
    keep: set[int] = set()
    hits = [i for i in rows if any(t in folded[i] for t in terms)]
    hits.sort(key=lambda i: (-sum(t in folded[i] for t in terms), i))
    firsts = [next((i for i in hits if t in folded[i]), hits[0]) for t in terms]
    hits = list(dict.fromkeys((*firsts, *hits)))  # each word is shown before more of one
    used = 0
    for i in hits:
        table = page.lines[i].table
        near = [j for j in rows if table and page.lines[j].table == table]
        if not near or sum(sent(page.lines[j].text) + 2 for j in near) > limit // 2:
            near = [*near[:1], *(j for j in rows if abs(j - i) <= AROUND)]
        new = [j for j in near if j not in keep]
        size = sum(sent(page.lines[j].text) + 2 for j in new)
        if used + size > limit - 400:
            if not keep:
                keep.update((*near[:1], i))
            break
        keep.update(new)
        used += size
    out = list(head)
    last = rows[0] - 1
    for j in sorted(keep):
        if j != last + 1:
            out.append("…")
        out.append(page.lines[j].text)
        last = j
    if last != rows[-1]:
        out.append("…")
    return cut(out, limit)[0]
