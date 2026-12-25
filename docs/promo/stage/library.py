"""https://library.example, the made-up library site the agent books a room on. Its pages are
served inside the agent's browser only (server.py routes its context here)."""

from html import escape
from typing import Any
from urllib.parse import parse_qs, urlsplit

HOURS = (10, 12, 14, 16, 18, 20)
# Rooms (by position) that are taken on Friday, by starting hour.
TAKEN = {0: {12, 18}, 1: {10, 12, 18}, 2: {14, 16, 18}, 3: {12, 14, 16}, 4: {10, 16, 20}}

CSS = """
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;flex-direction:column;background:#fbfaf6;color:#1d2a24;
 font:20px/1.5 "Apple SD Gothic Neo","Helvetica Neue",sans-serif;word-break:keep-all}
a{color:inherit;text-decoration:none}
header{background:#1f4a3a;color:#fff;padding:0 44px;height:88px;display:flex;align-items:center;gap:40px}
header b{font-size:27px;font-weight:700;margin-right:auto}
header a{font-size:18px;opacity:.86}
main{flex:1;padding:42px 44px}
h1{font-size:42px;line-height:1.25;margin:0 0 10px;font-weight:700}
h2{font-size:22px;margin:0 0 12px}
p{margin:0}.soft{color:#5b6a62}
footer{padding:22px 44px;border-top:1px solid #e3e0d6;color:#5b6a62;font-size:17px}
.hero{background:#e6eee6;margin:-42px -44px 34px;padding:54px 44px 48px}
.hero input{margin-top:20px;width:100%;height:68px;border:1px solid #b9c7bd;border-radius:6px;padding:0 22px;font:inherit;background:#fff}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin-bottom:40px}
.tile{display:block;background:#fff;border:1px solid #d9ddd3;border-radius:8px;padding:28px 22px 32px}
.tile b{display:block;font-size:25px;margin-bottom:6px}.tile span{font-size:18px}
.two{display:grid;grid-template-columns:1fr 1.35fr;gap:40px}
.row{display:flex;justify-content:space-between;gap:16px;padding:13px 0;border-top:1px solid #e3e0d6;font-size:18px}
.days{display:flex;gap:10px;margin:28px 0 26px}
.days a{flex:1;text-align:center;padding:17px 0;border:1px solid #cfd6cb;border-radius:6px;background:#fff;font-size:19px}
.days a.on{background:#1f4a3a;color:#fff;border-color:#1f4a3a;font-weight:700}
table{width:calc(100% + 8px);margin:0 -4px;border-collapse:separate;border-spacing:0 12px}
th{font-size:16px;font-weight:400;color:#5b6a62;text-align:center;padding:0 4px;letter-spacing:-.02em}
th:first-child,td:first-child{text-align:left;width:158px}
td{padding:0 4px}td b{display:block;font-size:21px;white-space:nowrap}td small{color:#5b6a62;font-size:17px}
.slot{height:78px;border-radius:6px;font-size:17px;display:flex;align-items:center;justify-content:center;white-space:nowrap}
.free{background:#cfe5d6;color:#123b2b;font-weight:700}.taken{background:#eeece5;color:#a19f95}
form{max-width:760px;margin-top:26px}
dl{margin:0 0 30px;background:#fff;border:1px solid #d9ddd3;border-radius:8px;padding:6px 26px}
dl div{display:flex;padding:15px 0;border-top:1px solid #ecebe3}dl div:first-child{border:0}
dt{width:190px;color:#5b6a62}dd{margin:0;font-weight:700}
label{display:block;margin-bottom:28px;font-weight:700}
label input[type=text]{display:block;margin-top:10px;width:100%;height:64px;border:1px solid #b9c7bd;border-radius:6px;padding:0 20px;font:inherit;font-weight:400;background:#fff;caret-color:transparent}
input:focus{outline:3px solid #86b79b;outline-offset:1px}
.check{display:flex;align-items:center;gap:14px;font-weight:400;margin:0 0 16px}
.check input{width:28px;height:28px;margin:0;accent-color:#1f4a3a}
.extras{margin-bottom:34px}
button{height:70px;padding:0 52px;border:0;border-radius:6px;background:#1f4a3a;color:#fff;font:inherit;font-size:22px;font-weight:700}
.ok{width:76px;height:76px;border-radius:50%;background:#1f4a3a;color:#fff;font-size:40px;display:grid;place-items:center;margin-bottom:22px}
.number{font-size:52px;font-weight:700;letter-spacing:.02em;margin:4px 0 32px}
"""


def _shell(w: dict[str, Any], title: str, body: str) -> str:
    nav = "".join(
        f'<a href="/rooms">{n}</a>' if i == 1 else f"<a>{n}</a>" for i, n in enumerate(w["nav"])
    )
    return (
        f'<!doctype html><html lang="{w["lang"]}"><meta charset="utf-8"><title>{title}</title><style>{CSS}</style>'
        f"<header><b>{w['name']}</b>{nav}</header><main>{body}</main><footer>{w['footer']}</footer></html>"
    )


def _front(w: dict[str, Any]) -> str:
    tiles = "".join(
        f'<a class="tile" aria-label="{name}"{" href=/rooms" if i == 0 else ""}><b>{name}</b><span class="soft">{note}</span></a>'
        for i, (name, note) in enumerate(w["tiles"])
    )
    hours = "".join(f'<div class="row"><span>{n}</span><b>{h}</b></div>' for n, h in w["hours"])
    news = "".join(f'<div class="row"><span>{n}</span></div>' for n in w["news"])
    return _shell(
        w,
        w["name"],
        f'<div class="hero"><h1>{w["hero"]}</h1><input type="search" placeholder="{w["search"]}"></div>'
        f'<div class="tiles">{tiles}</div>'
        f'<div class="two"><section><h2>{w["today"]}</h2>{hours}</section><section><h2>{w["notices"]}</h2>{news}</section></div>',
    )


def _rooms(w: dict[str, Any], day: int) -> str:
    days = "".join(
        f'<a href="/rooms?day={i}"{" class=on" if i == day else ""}>{name}</a>'
        for i, name in enumerate(w["days"])
    )
    head = "".join(f"<th>{h}:00–{h + 2}:00</th>" for h in HOURS)
    rows = ""
    for i, (name, seats) in enumerate(w["rooms"]):
        cells = ""
        for h in HOURS:
            # Another day has other holes: Thursday is nearly full.
            taken = h in TAKEN[i] if day == 1 else h < 14 or (h + i + day) % 3 != 0
            span = f"{name} {h}:00–{h + 2}:00"
            cells += (
                f'<td><span class="slot taken">{w["taken"]}</span></td>'
                if taken
                else f'<td><a class="slot free" href="/book?room={i}&from={h}" aria-label="{span}">{w["free"]}</a></td>'
            )
        rows += f"<tr><td><b>{name}</b><small>{w['seats'].format(seats)}</small></td>{cells}</tr>"
    return _shell(
        w,
        f"{w['rooms_title']} · {w['name']}",
        f'<h1>{w["rooms_title"]}</h1><p class="soft">{w["pick"]}</p><nav class="days">{days}</nav>'
        f"<table><tr><th>{w['room']}</th>{head}</tr>{rows}</table>",
    )


def _facts(w: dict[str, Any], *more: tuple[str, str]) -> str:
    facts = [
        (w["when"], f"{w['date']} 16:00–18:00"),
        (w["where"], w["floor"]),
        (w["people"], "4"),
        *more,
    ]
    return "<dl>" + "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in facts) + "</dl>"


def _book(w: dict[str, Any]) -> str:
    return _shell(
        w,
        f"{w['book_title']} · {w['name']}",
        f'<h1>{w["book_title"]}</h1><form method="post" action="/done">{_facts(w)}'
        f'<label>{w["purpose"]}<input type="text" name="purpose" aria-label="{w["purpose"]}" autocomplete="off"></label>'
        f'<div class="extras"><h2>{w["extras"]}</h2>'
        f'<label class="check"><input type="checkbox" name="projector">{w["projector"]}</label>'
        f'<label class="check"><input type="checkbox" name="markers">{w["markers"]}</label></div>'
        f'<button type="submit">{w["book"]}</button></form>',
    )


def _done(w: dict[str, Any], form: dict[str, list[str]]) -> str:
    more = [(w["purpose"], escape(form["purpose"][0]))] if form.get("purpose") else []
    if "projector" in form:
        more.append((w["extras"], w["with"]))
    return _shell(
        w,
        f"{w['done_title']} · {w['name']}",
        f'<div class="ok">✓</div><h1>{w["done_title"]}</h1><p class="soft">{w["done"]}</p>'
        f'<p class="soft" style="margin-top:34px">{w["number"]}</p><p class="number">R-0416-16B</p>{_facts(w, *more)}',
    )


def page(words: dict[str, Any], url: str, body: str | None) -> str | None:
    parts = urlsplit(url)
    if parts.path == "/":
        return _front(words)
    if parts.path == "/rooms":
        return _rooms(words, int(parse_qs(parts.query).get("day", ["0"])[0]))
    if parts.path == "/book":
        return _book(words)
    if parts.path == "/done":
        return _done(words, parse_qs(body or ""))
    return None
