"""The app's language: the setting, and the guard that keeps every wording in both."""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from fastapi.testclient import TestClient

import argos
from argos import i18n
from argos.config import Settings
from argos.main import create_app

URL = "/api/v1/settings/language"
SOURCE = Path(argos.__file__).parent


def test_a_new_install_has_no_language_and_an_older_one_is_korean(client: TestClient) -> None:
    assert client.get(URL).json() == {"language": None}
    client.put("/api/v1/setup", json={"done": True})
    assert client.get(URL).json() == {"language": "ko"}


def test_the_language_is_the_servers_at_once_and_after_a_restart(
    client: TestClient, settings: Settings
) -> None:
    file = settings.data_dir / "language"
    assert (i18n.t("저장", "Save"), file.read_text()) == ("저장", "ko")

    assert client.put(URL, json={"language": "en"}).json() == {"language": "en"}
    assert client.get(URL).json() == {"language": "en"}
    assert (i18n.t("저장", "Save"), file.read_text()) == ("Save", "en")
    entry = client.get("/api/v1/events-log", params={"object_type": "app_setting"}).json()[0]
    assert (entry["object_id"], entry["actor"]) == ("language", "user")

    i18n.set_language("ko")
    file.unlink()
    with TestClient(create_app(settings)):
        assert (i18n.language(), file.read_text()) == ("en", "en")


def test_undo_brings_the_language_back(client: TestClient, settings: Settings) -> None:
    for language in ("ko", "en"):
        client.put(URL, json={"language": language})
    change, choice = client.get("/api/v1/events-log", params={"object_type": "app_setting"}).json()
    assert i18n.language() == "en"
    for entry, before in ((change, "ko"), (choice, None)):
        assert client.post(f"/api/v1/events-log/{entry['id']}/undo").status_code == 200
        assert client.get(URL).json() == {"language": before}
        assert (i18n.language(), (settings.data_dir / "language").read_text()) == ("ko", "ko")


def test_only_the_two_languages(client: TestClient) -> None:
    assert client.put(URL, json={"language": "fr"}).status_code == 422
    assert client.get(URL).json() == {"language": None}


# Every wording in both languages ----------------------------------------------------------

HANGUL = re.compile("[\u3131-\u318e\uac00-\ud7a3]")

# Hangul that is no wording of Argos: file -> (a pattern of the whole string, why it stays).
ALLOWED: dict[str, list[tuple[str, str]]] = {
    "src/argos/agent_browser.py": [(r"\(node, risky\) => .*", "reads what web pages say")],
    "src/argos/command.py": [("오늘|내일|모레", "days as the user types them")],
    "src/argos/connectors.py": [
        (r"\(제목 없음\)|과제|리뷰 요청 · ", "Argos's own words as stored hashes hold them")
    ],
    "src/argos/perception.py": [("키체인 접근|암호", "names of macOS apps")],
}


def findings(source: str, file: str) -> Iterator[str]:
    """`file:line: why: text` for each Hangul string outside the first argument of `t()` (or
    inside the second), and each `t()` that runs at import. Docstrings and what a call like
    `re.compile("오늘|내일")` looks for are left out."""
    allowed = "|".join(f"(?:{pattern})" for pattern, _ in ALLOWED.get(file, []))

    def visit(node: ast.AST, why: str | None, at_import: bool) -> Iterator[str]:
        def report(why: str, text: str) -> str:
            return f"{file}:{getattr(node, 'lineno', 0)}: {why}: {' '.join(text.split())[:80]}"

        match node:
            case ast.Constant(value=str(text)):
                if why and HANGUL.search(text) and not re.fullmatch(allowed, text, re.DOTALL):
                    yield report(why, text)
            case ast.Expr(value=ast.Constant()):  # a docstring
                pass
            case ast.Call(func=ast.Name("t") | ast.Attribute(ast.Name("i18n"), "t")):
                if at_import:
                    yield report("t() runs at import", ast.unparse(node))
                for position, child in enumerate(ast.iter_child_nodes(node)):
                    kind = [None, None, "Hangul in the English"]  # t itself, ko, en
                    yield from visit(child, kind[position], at_import)
            case ast.Call(func=ast.Attribute(ast.Name("re")), args=[pattern, *_]):
                for child in ast.iter_child_nodes(node):
                    yield from visit(child, None if child is pattern else why, at_import)
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                # The body runs later; decorators, defaults and annotations run here.
                body = node.body if isinstance(node.body, list) else [node.body]
                for child in ast.iter_child_nodes(node):
                    yield from visit(child, why, at_import and child not in body)
            case _:
                for child in ast.iter_child_nodes(node):
                    yield from visit(child, why, at_import)

    yield from visit(ast.parse(source), "not in t()", True)


def test_the_guard_sees_what_it_should() -> None:
    source = '''
"""문서"""
A = "가"
B = t("나", "b")
P = re.compile("오늘|내일")

class C:
    x: str = t("다", "c")

    def f(self, y: str = t("라", "d")) -> str:
        """설명"""
        g = lambda: t("마", "e")
        return t(f"{y}개", f"{y} 바") + i18n.t("사", "f") + f"{y}개" + re.sub("아", "자", y)
'''
    assert [f.removeprefix("x.py:") for f in findings(source, "x.py")] == [
        "3: not in t(): 가",
        "4: t() runs at import: t('나', 'b')",
        "8: t() runs at import: t('다', 'c')",
        "10: t() runs at import: t('라', 'd')",
        "13: Hangul in the English: 바",
        "13: not in t(): 개",
        "13: not in t(): 자",
    ]


def test_every_wording_is_in_both_languages() -> None:
    found = [
        finding
        for path in sorted(SOURCE.rglob("*.py"))
        for finding in findings(path.read_text(), f"src/argos/{path.relative_to(SOURCE)}")
    ]
    assert not found, "\n" + "\n".join(found)
