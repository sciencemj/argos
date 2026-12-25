"""One invented day (Thursday 15 April 2027, Seoul time) in Korean and English, side by
side: what is in the app that morning, and what the model says and does. No real person,
company, site or address; every site is under .example."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

DAY = datetime(2027, 4, 15, tzinfo=timezone(timedelta(hours=9)))
LIBRARY = "https://library.example/"


def at(days: int, hour: int, minute: int = 0) -> str:
    """A time in the story: days from the 15th."""
    return (DAY + timedelta(days=days, hours=hour, minutes=minute)).isoformat()


@dataclass(frozen=True)
class Ref:
    """The page element with this name, looked up in the page the model just read."""

    name: str


@dataclass(frozen=True)
class IdOf:
    """The id of the item with this title, looked up in the list the model just got."""

    title: str


@dataclass
class Turn:
    """One model call: what it reports while it works (`loading`, `thinking`), then text,
    tool calls or both."""

    text: str = ""
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    states: tuple[str, ...] = ()


def story(lang: str) -> dict[str, Any]:
    def t(ko: Any, en: Any) -> Any:
        return ko if lang == "ko" else en

    criteria = t("중간 발표 평가 기준.pdf", "Midterm grading criteria.pdf")
    sleep = t("수면 기록.md", "Sleep log.md")
    room = t("스터디룸 B", "Study room B")
    slides_left = t("발제 자료 만들기", "Discussion handout")
    spaces = [
        ("capstone", t("캡스톤", "Capstone"), False),
        ("algorithms", t("알고리즘", "Algorithms"), False),
        ("books", t("독서 모임", "Book club"), False),
        ("health", t("건강 기록", "Health log"), True),
    ]
    asks = {
        "plan": t(
            "월요일 3시에 중간 발표 잡아 줘. 전날 밤까지 슬라이드 초안도 할 일로 넣어 줘",
            "Midterm talk Monday at 3. Slide draft due the night before",
        ),
        "room": t(
            "내일 4시에 네 명이 발표 연습할 스터디룸 예약해 줘",
            "Book a study room for four tomorrow at 4 so we can rehearse",
        ),
        "criteria": t(
            "중간 발표에서 배점이 제일 큰 게 뭐야?", "What counts most in the midterm presentation?"
        ),
        "dijkstra": t(
            "다익스트라는 왜 음수 간선이 있으면 틀려? 짧은 예로 보여 줘",
            "Why does Dijkstra fail with negative edges? Give an example",
        ),
        "sleep": t("이번 주에 제일 못 잔 날이 언제야?", "Which night did I sleep worst this week?"),
        "delete": t(
            f"다음 모임 발제는 다른 사람이 하기로 했어. ‘{slides_left}’는 지워 줘",
            f"I'm not leading next time. Delete “{slides_left}”",
        ),
    }
    say = {
        "plan": [
            Turn(
                calls=[
                    (
                        "create_event",
                        {
                            "title": t("중간 발표", "Midterm presentation"),
                            "starts_at": at(4, 15),
                            "ends_at": at(4, 16),
                        },
                    ),
                    (
                        "create_task",
                        {"title": t("슬라이드 초안", "Draft the slides"), "due_at": at(3, 21)},
                    ),
                ],
                states=("loading",),
            ),
            Turn(
                t(
                    "4월 19일 월요일 오후 3시에 **중간 발표**를 잡았어요. **슬라이드 초안**은 "
                    "일요일 밤 9시까지 할 일로 넣어 뒀어요.",
                    "The **midterm presentation** is on Monday, April 19 at 15:00. "
                    "**Draft the slides** is a task due Sunday at 21:00.",
                )
            ),
        ],
        "room": [
            Turn(calls=[("browser_open", {"url": LIBRARY})]),
            Turn(calls=[("browser_click", {"ref": Ref(t("스터디룸 예약", "Study rooms"))})]),
            Turn(calls=[("browser_click", {"ref": Ref(t("16일 금요일", "Friday 16"))})]),
            Turn(calls=[("browser_click", {"ref": Ref(f"{room} 16:00–18:00")})]),
            Turn(
                calls=[
                    (
                        "browser_type",
                        {
                            "ref": Ref(t("이용 목적", "Purpose")),
                            "text": t("캡스톤 중간 발표 연습", "Capstone midterm rehearsal"),
                        },
                    )
                ]
            ),
            Turn(
                t(
                    f"내일 16:00–18:00에 4인실 {room}가 비어 있어요. 이대로 예약할게요.",
                    f"{room} seats four and is free tomorrow, 16:00–18:00. I'll book it.",
                ),
                calls=[("browser_click", {"ref": Ref(t("예약하기", "Book this room"))})],
            ),
            Turn(
                calls=[
                    (
                        "create_event",
                        {
                            "title": t("발표 연습", "Presentation rehearsal"),
                            "location": t(f"도서관 2층 {room}", f"Library, floor 2, {room}"),
                            "starts_at": at(1, 16),
                            "ends_at": at(1, 18),
                        },
                    )
                ]
            ),
            Turn(
                t(
                    f"도서관 2층 **{room}**를 내일 16:00–18:00로 예약했어요.  \n"
                    "일정에도 **발표 연습**으로 넣어 뒀어요.",
                    f"**{room}** on floor 2 is yours tomorrow, 16:00–18:00.  \n"
                    "I added **Presentation rehearsal** to your events too.",
                )
            ),
        ],
        "criteria": [
            Turn(
                calls=[
                    (
                        "search_knowledge",
                        {"query": t("중간 발표 평가 배점", "midterm presentation grading points")},
                    )
                ]
            ),
            Turn(
                t(
                    "**문제 정의와 근거**가 35점으로 가장 커요. 그다음이 시연 25점, 결과 분석 20점이에요. "
                    "사용자 인터뷰를 직접 인용하면 근거 점수를 더 받을 수 있어요.  \n"
                    f"출처: {criteria}, 2쪽",
                    "**Problem and evidence** counts most: 35 points. The demo is next with 25, then "
                    "analysis of results with 20. Quoting your own user interviews earns more of the "
                    f"evidence points.  \nSource: {criteria}, page 2",
                )
            ),
        ],
        "dijkstra": [
            Turn(
                t(
                    "다익스트라는 **한번 꺼낸 정점의 거리는 더 줄지 않는다**고 보고 확정해요. "
                    "음수 간선이 있으면 이 가정이 깨져요.\n\n"
                    "- 간선: A→B 2, A→C 3, C→B −2\n"
                    "- B를 거리 2로 먼저 확정해요.\n"
                    "- 그런데 A→C→B는 3 − 2 = **1**이라 더 짧아요.\n\n"
                    "음수 간선이 있을 땐 벨만-포드를 쓰면 돼요.",
                    "Dijkstra settles a vertex the moment it takes it out, on the belief that **its "
                    "distance can't get any shorter**. A negative edge breaks that.\n\n"
                    "- Edges: A→B 2, A→C 3, C→B −2\n"
                    "- It settles B first, at distance 2.\n"
                    "- But A→C→B is 3 − 2 = **1**, which is shorter.\n\n"
                    "With negative edges, use Bellman–Ford instead.",
                ),
                states=("loading", "thinking"),
            )
        ],
        "sleep": [
            Turn(
                calls=[
                    (
                        "search_knowledge",
                        {"query": t("이번 주 수면 시간", "hours of sleep this week")},
                    )
                ]
            ),
            Turn(
                t(
                    "**화요일 밤**이에요. 5시간 10분 잤고, 새벽 1시 50분에 잠들었어요. "
                    "다른 날은 모두 6시간 30분 넘게 잤어요.  \n"
                    f"출처: {sleep}",
                    "**Tuesday night.** You slept 5 h 10 min and fell asleep at 01:50. "
                    f"Every other night was over 6 h 30 min.  \nSource: {sleep}",
                )
            ),
        ],
        "delete": [
            Turn(calls=[("list_tasks", {})]),
            Turn(
                t(
                    f"독서 모임의 ‘{slides_left}’를 지울게요.",
                    f"I'll delete “{slides_left}” from Book club.",
                ),
                calls=[("delete_task", {"id": IdOf(slides_left)})],
            ),
            Turn(t(f"‘{slides_left}’를 지웠어요.", f"“{slides_left}” is deleted.")),
        ],
    }
    return {
        "lang": lang,
        "spaces": spaces,
        "asks": asks,
        "say": say,
        "room": room,
        # What the user types elsewhere, and what shoot.mjs looks for on the screen.
        "words": {
            "criteria_query": t("평가 배점", "grading points"),
            "criteria_file": criteria,
            "first_task": t("회의 안건 정리", "Meeting agenda"),
            "deleted_task": slides_left,
            "quick": t("/task 노트북 충전하기 오늘 23:00", "/task Charge the laptop 4/15 23:00"),
            "quick_made": t("노트북 충전하기", "Charge the laptop"),
            "outside_agent": "coding-agent",
            "outside_task": t("API 문서 검토", "Review the API docs"),
        },
        "events": [
            ("algorithms", t("알고리즘 강의", "Algorithms lecture"), at(0, 10, 30), at(0, 11, 45)),
            ("capstone", t("캡스톤 팀 회의", "Capstone team meeting"), at(0, 14), at(0, 15)),
            ("books", t("독서 모임", "Book club"), at(0, 19, 30), at(0, 21)),
        ],
        # space, title, due, status
        "tasks": [
            ("capstone", t("회의 안건 정리", "Meeting agenda"), at(0, 13), "todo"),
            ("algorithms", t("그래프 과제 제출", "Graph assignment"), at(0, 23, 30), "todo"),
            (
                "capstone",
                t("사용자 인터뷰 정리", "Sum up the user interviews"),
                at(2, 18),
                "in_progress",
            ),
            ("capstone", t("API 문서 검토", "Review the API docs"), at(5, 18), "todo"),
            ("books", t("3장까지 읽기", "Read up to chapter 3"), at(6, 19), "todo"),
            ("books", slides_left, at(7, 18), "todo"),
        ],
        "bot": ("tutor", t("튜터", "Tutor"), t("차근차근 설명해요.", "Explains step by step.")),
        "cloud": t("클라우드 모델", "Cloud model"),
        "criteria": {
            "file": criteria,
            "pages": _criteria(t),
        },
        "files": [
            (
                "capstone",
                t("팀 회의록 4월 8일.md", "Team notes April 8.md"),
                t(
                    "# 팀 회의록 4월 8일\n\n## 정한 것\n\n- 발표는 문제, 시연, 결과 순서로 한다.\n"
                    "- 시연은 녹화본도 준비한다.\n\n## 다음 회의까지\n\n- 인터뷰 여섯 건 정리\n- API 문서 초안\n",
                    "# Team notes April 8\n\n## Decided\n\n- Order of the talk: problem, demo, results.\n"
                    "- Record the demo as a backup.\n\n## Before the next meeting\n\n"
                    "- Sum up the six interviews\n- First version of the API docs\n",
                ),
            ),
            (
                "health",
                sleep,
                t(
                    "# 수면 기록\n\n## 이번 주 수면 시간\n\n"
                    "- 일요일 밤: 7시간 5분, 23시 40분에 잠듦\n"
                    "- 월요일 밤: 6시간 40분, 0시 20분에 잠듦\n"
                    "- 화요일 밤: 5시간 10분, 1시 50분에 잠듦\n"
                    "- 수요일 밤: 7시간 20분, 23시 30분에 잠듦\n",
                    "# Sleep log\n\n## Hours of sleep this week\n\n"
                    "- Sunday night: 7 h 5 min, asleep at 23:40\n"
                    "- Monday night: 6 h 40 min, asleep at 00:20\n"
                    "- Tuesday night: 5 h 10 min, asleep at 01:50\n"
                    "- Wednesday night: 7 h 20 min, asleep at 23:30\n",
                ),
            ),
        ],
        # A linked Obsidian vault: one folder of notes, shown with its own chip.
        "vault": {
            t("발표/발표 구성 메모.md", "Talk/Outline of the talk.md"): t(
                "# 발표 구성 메모\n\n1. 왜 이 문제인가: 인터뷰 인용 두 개\n2. 시연 3분\n3. 결과와 한계\n",
                "# Outline of the talk\n\n1. Why this problem: two interview quotes\n2. Demo, 3 minutes\n"
                "3. Results and limits\n",
            ),
            t("발표/예상 질문.md", "Talk/Likely questions.md"): t(
                "# 예상 질문\n\n- 표본이 여섯 명이면 충분한가?\n- 다른 앱과 무엇이 다른가?\n",
                "# Likely questions\n\n- Are six interviews enough?\n- What sets this apart from other apps?\n",
            ),
        },
        "connectors": {
            "calendars": [t("집", "Home"), t("학교", "School")],
            "courses": [t("캡스톤 디자인", "Capstone Design"), t("알고리즘", "Algorithms")],
            "account": t("학생", "student"),
            "apple_id": "student@mail.example",
        },
        "library": _library(t, room),
    }


def _criteria(t: Any) -> list[str]:
    """The pages of the grading-criteria PDF, as HTML."""
    rows = t(
        [
            ("문제 정의와 근거", 35, "누구의 어떤 문제인지, 인터뷰나 자료로 뒷받침했는지"),
            ("시연", 25, "핵심 기능이 3분 안에 끊기지 않고 돌아가는지"),
            ("결과 분석", 20, "수치와 한계를 함께 말했는지"),
            ("전달", 10, "시간 배분과 발표 자료의 읽기 쉬움"),
            ("질의응답", 10, "질문의 뜻을 짚어 답했는지"),
        ],
        [
            ("Problem and evidence", 35, "Whose problem it is, backed by interviews or sources"),
            ("Demo", 25, "The core feature runs without a break within 3 minutes"),
            ("Analysis of results", 20, "Numbers together with their limits"),
            ("Delivery", 10, "Timing, and slides that are easy to read"),
            ("Questions", 10, "The answer meets the point of the question"),
        ],
    )
    table = "".join(f"<tr><td>{n}</td><td>{p}</td><td>{d}</td></tr>" for n, p, d in rows)
    return [
        t(
            "<h1>중간 발표 평가 기준</h1><p>캡스톤 디자인 2027년 1학기</p><h2>일정</h2>"
            "<p>발표는 팀마다 15분, 질의응답은 5분이다. 발표 자료는 시작 전에 올린다.</p>",
            "<h1>Midterm grading criteria</h1><p>Capstone Design, spring 2027</p><h2>Schedule</h2>"
            "<p>Each team has 15 minutes to present and 5 minutes for questions. Upload the slides "
            "before you start.</p>",
        ),
        t("<h2>중간 발표 평가 배점</h2>", "<h2>Midterm presentation grading points</h2>")
        + f"<table>{table}</table>"
        + t(
            "<p>직접 한 사용자 인터뷰를 인용하면 문제 정의와 근거에서 더 높은 점수를 준다.</p>",
            "<p>Quoting user interviews you did yourselves earns more of the problem and evidence points.</p>",
        ),
        t(
            "<h2>준비물</h2><p>노트북, 화면 연결 단자, 시연 녹화본.</p>",
            "<h2>What to bring</h2><p>A laptop, a display adapter and a recording of the demo.</p>",
        ),
    ]


def _library(t: Any, room: str) -> dict[str, Any]:
    """The words of the made-up library site (library.py draws it)."""
    return {
        "lang": t("ko", "en"),
        "name": t("중앙도서관", "Main Library"),
        "nav": t(
            ["자료 찾기", "스터디룸", "열람실", "이용 안내"],
            ["Catalog", "Rooms", "Reading rooms", "Visit"],
        ),
        "hero": t("무엇을 도와드릴까요?", "How can we help?"),
        "search": t("책, 논문, 저널 검색", "Search books, papers and journals"),
        "tiles": t(
            [
                ("스터디룸 예약", "2명부터 8명까지, 하루 두 시간"),
                ("열람실 자리", "지금 비어 있는 자리 보기"),
                ("빌린 책", "반납일 확인과 연장"),
            ],
            [
                ("Study rooms", "For 2 to 8 people, two hours a day"),
                ("Reading room seats", "See which seats are free now"),
                ("Your loans", "Due dates and renewals"),
            ],
        ),
        "today": t("오늘 여는 시간", "Open today"),
        "hours": t(
            [("종합자료실", "09:00–21:00"), ("열람실", "06:00–24:00"), ("스터디룸", "10:00–22:00")],
            [
                ("Main collection", "09:00–21:00"),
                ("Reading rooms", "06:00–24:00"),
                ("Study rooms", "10:00–22:00"),
            ],
        ),
        "notices": t("알림", "Notices"),
        "news": t(
            [
                "시험 기간에는 열람실을 24시간 엽니다",
                "3층 복합기를 새것으로 바꿨습니다",
                "4월의 책 전시: 처음 읽는 통계",
            ],
            [
                "Reading rooms stay open all night during exams",
                "New printers on floor 3",
                "April display: a first book on statistics",
            ],
        ),
        "rooms_title": t("스터디룸 예약", "Study rooms"),
        "pick": t(
            "날짜와 시간을 고르세요. 한 번에 두 시간씩 쓸 수 있어요.",
            "Pick a day and a time. Rooms are booked for two hours.",
        ),
        "days": t(
            ["15일 목요일", "16일 금요일", "17일 토요일", "18일 일요일", "19일 월요일"],
            ["Thursday 15", "Friday 16", "Saturday 17", "Sunday 18", "Monday 19"],
        ),
        "room": t("방", "Room"),
        "rooms": [
            (t("스터디룸 A", "Study room A"), 2),
            (room, 4),
            (t("스터디룸 C", "Study room C"), 4),
            (t("스터디룸 D", "Study room D"), 6),
            (t("스터디룸 E", "Study room E"), 8),
        ],
        "seats": t("{}명", "Seats {}"),
        "free": t("비어 있음", "Free"),
        "taken": t("예약됨", "Taken"),
        "book_title": t("예약 확인", "Your booking"),
        "date": t("4월 16일 금요일", "Friday, April 16"),
        "when": t("날짜와 시간", "Date and time"),
        "where": t("장소", "Place"),
        "floor": t(f"2층 {room} (4인실)", f"{room}, floor 2 (seats 4)"),
        "people": t("인원", "People"),
        "purpose": t("이용 목적", "Purpose"),
        "extras": t("필요한 것", "Extras"),
        "projector": t("빔프로젝터 쓰기", "Use the projector"),
        "markers": t("화이트보드 펜 빌리기", "Borrow whiteboard pens"),
        "book": t("예약하기", "Book this room"),
        "done_title": t("예약했습니다", "You're booked"),
        "done": t(
            "시작 10분 전부터 들어갈 수 있어요.", "You can go in 10 minutes before the start."
        ),
        "number": t("예약 번호", "Booking number"),
        "with": t("빔프로젝터", "Projector"),
        "footer": t("중앙도서관 · 평일 09:00–21:00", "Main Library · Weekdays 09:00–21:00"),
    }
