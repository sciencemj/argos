"""The page as the model reads it: what is kept, what is cut, and how it is searched."""

from argos import page_text


def rows(name: str, first_ref: int) -> str:
    out = [f'      - heading "{name}" [level=2] [ref=e{first_ref}]']
    out.append(f"      - table [ref=e{first_ref + 1}]:")
    out.append(f"        - rowgroup [ref=e{first_ref + 2}]:")
    for label, value in (("Currency in USD", "Next Year (2027)"), ("Avg. Estimate", "14.92")):
        out.append("          - row [ref=e9]:")
        out.append(f'            - cell "{label}" [ref=e9]')
        out.append(f'            - cell "{value}" [ref=e9]')
    return "\n".join(out)


PAGE = f"""\
- generic [active] [ref=e1]:
  - generic:
    - link "Skip" [ref=e2] [cursor=pointer]:
      - /url: "#main"
  - banner [ref=e3]:
    - generic [ref=e4]
    - search [ref=e5]:
      - searchbox "Search quotes" [ref=e6]
    - navigation "Site" [ref=e7]:
      - list [ref=e8]:
        - listitem [ref=e9]:
          - link "Mail" [ref=e10] [cursor=pointer]:
            - /url: https://mail.example/?token=abcdef
  - main [ref=e20]:
    - generic [ref=e21]:
      - heading "Alphabet: Inc" [level=1] [ref=e22]
      - generic [ref=e23]:
        - generic [ref=e24]: "2"
        - generic [ref=e25]: "8"
        - generic [ref=e26]: "9"
        - generic [ref=e27]: .
        - generic [ref=e28]: "4"
      - paragraph [ref=e29]:
        - text: Owned by
        - 'link "Google: search" [ref=e30] [cursor=pointer]':
          - /url: /wiki/Google
        - text: since 2015.
      - tablist [ref=e31]:
        - tab "GAAP" [selected] [ref=e32]
        - tab "Normalized" [ref=e33] [cursor=pointer]
      - generic [ref=e34] [cursor=pointer]: Show all
      - checkbox "Adjusted" [checked] [disabled] [ref=e35]
      - link [ref=e36] [cursor=pointer]:
        - /url: "#"
        - img "Daily News" [ref=e37]
      - img [ref=e38]
{rows("Revenue Estimate", 40)}
{rows("Earnings Estimate", 50)}
      - region "Shop" [ref=e60]:
        - iframe [ref=e61]:
          - /baseURI: https://shop.example/x
          - generic [ref=f2e1]:
            - tab "지금뜨는" [ref=f2e7] [cursor=pointer]
      - generic [ref=e70]: After the shop
  - contentinfo [ref=e80]:
    - link "Terms of use" [ref=e81] [cursor=pointer]:
      - /url: /terms
"""


def shown(whole: bool = False) -> str:
    return "\n".join(line.text for line in page_text.read(PAGE, whole)[0].lines)


def test_the_main_content_is_shown_with_what_is_needed_to_use_it() -> None:
    text = shown()
    assert page_text.read(PAGE)[1] is False
    for kept in (
        "# Alphabet: Inc [ref=e22]",
        "289.4",
        'Owned by link "Google: search" [ref=e30] since 2015.',
        'tab "GAAP" [selected] [ref=e32]',
        'tab "Normalized" [ref=e33]',
        "Show all",
        "[ref=e34]",  # not a button, but it can be pressed
        'checkbox "Adjusted" [checked] [disabled] [ref=e35]',
        'link "Daily News" [ref=e36]',  # named by the picture in it
        "| Avg. Estimate | 14.92",
        'tab "지금뜨는" [ref=f2e7]',  # inside a frame
        'searchbox "Search quotes" [ref=e6]',  # outside the main content, but needed
    ):
        assert kept in text, kept
    for dropped in ("/url", "http", "cursor", "generic", "rowgroup", "Mail", "Terms", "ref=e9]"):
        assert dropped not in text, dropped


def test_the_whole_page_on_request_or_without_a_usable_main_region() -> None:
    assert "Mail" in shown(whole=True) and "Terms of use" in shown(whole=True)
    empty = '- main [ref=e1]\n- link "Only this" [ref=e2] [cursor=pointer]'
    page, whole = page_text.read(empty)
    assert whole and [line.text for line in page.lines] == ['link "Only this" [ref=e2]']
    # The main region of an embedded page is not this page's.
    frame = "- iframe [ref=e1]:\n  - main [ref=f1e1]:\n    - text: " + "글 " * 200
    assert page_text.read(frame + "\n- text: outside")[1] is True


def test_a_cut_ends_between_lines_and_counts_as_it_is_sent() -> None:
    lines = [f'link "{i}"' for i in range(100)]
    text, cut = page_text.cut(lines, 200)
    assert cut and text.splitlines() == lines[: len(text.splitlines())]
    assert page_text.sent(text) <= 200
    assert page_text.cut(lines[:3], 200) == ("\n".join(lines[:3]), False)
    assert page_text.cut(["가" * 500], 100) == ("가" * 50, True)


def test_find_gives_the_whole_section_with_its_headings_and_refs() -> None:
    found = page_text.find(PAGE, "earnings ESTIMATE")
    first = found.text.split("\n\n")[0]
    assert "In: Alphabet: Inc > Earnings Estimate" in first and "[ref=e50]" in first
    assert "| Currency in USD | Next Year (2027)" in first and "| Avg. Estimate | 14.92" in first
    assert "Revenue" not in first and found.together and not found.missing
    # In a frame, and in what the main view leaves out.
    assert "[ref=f2e7]" in page_text.find(PAGE, "지금뜨는").text
    assert "After the shop" not in page_text.find(PAGE, "지금뜨는").text
    assert "[ref=e81]" in page_text.find(PAGE, "terms").text


def test_find_says_what_is_not_there() -> None:
    nothing = page_text.find(PAGE, "dividend yield")
    assert nothing.text == "" and nothing.missing == ["dividend", "yield"]
    some = page_text.find(PAGE, "earnings dividend")
    assert some.text and some.missing == ["dividend"]
    apart = page_text.find(PAGE, "revenue 지금뜨는")
    assert apart.text and not apart.missing and not apart.together


def test_find_in_a_long_section_shows_the_lines_around_each_word() -> None:
    lines = [f"- paragraph [ref=e{i}]: line {i} {'x' * 60}" for i in range(400)]
    lines[300] = "- paragraph [ref=e300]: the needle is here"
    found = page_text.find("\n".join(lines), "needle").text
    assert "needle" in found and "line 299 " in found and "line 306 " in found
    assert "line 100 " not in found and found.startswith("…") and len(found) < 2_000
    many = "\n".join(f'- heading "Part {i} news" [level=2]\n- text: {"y" * 900}' for i in range(40))
    found_many = page_text.find(many, "news")
    assert found_many.more > 0 and page_text.sent(found_many.text) <= page_text.MAX_FIND_CHARS


def test_the_pages_own_search_comes_first() -> None:
    main = "- main:\n  - text: " + "기사 " * 200 + '\n  - searchbox "이 표에서 검색" [ref=e9]'
    skip = '- link "검색 바로가기" [ref=e1]\n'
    link = '- banner:\n  - link "검색" [ref=e2] [cursor=pointer]:\n    - /url: javascript:;\n'
    field = '- search:\n  - combobox "검색어" [ref=e3]\n'

    def first(snapshot: str, whole: bool = False) -> str:
        return page_text.read(snapshot, whole)[0].lines[0].text

    assert first(skip + link + main) == 'This page\'s search: link "검색" [ref=e2]'
    assert first(link + field + main) == 'This page\'s search: combobox "검색어" [ref=e3]'
    assert first(main).endswith('searchbox "이 표에서 검색" [ref=e9]')
    assert "search:" not in first(link + main, whole=True)
    assert "search:" not in first(
        '- link "올해 검색 시장을 뒤흔든 회사들과 그 뒤에 있는 사람들 이야기" [ref=e1]'
    )
