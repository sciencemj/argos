"""The word lists that read what people and web pages say: English has what Korean has, and
ordinary words are left alone."""

import time

import pytest

from argos.agent_browser import Element
from argos.perception import redact
from argos.privacy import SENSITIVE
from argos.router import TOOLISH, RuleRouterAdapter


@pytest.mark.parametrize(
    "name",
    [
        *(
            "과제 제출",
            "결제하기",
            "주문 취소",
            "회원 탈퇴",
            "수강신청",
            "약관에 동의",
            "구독 해지",
        ),
        *("Submit", "Pay now", "Payment", "Buy now", "Place order", "Order now", "Orders"),
        *("Delete", "Send", "Transfer", "I agree", "Check out", "Proceed to check out"),
        *("Cancel", "Cancel subscription", "cancel하기", "btn_cancel", "Unsubscribe", "Withdraw"),
        *("Accept all cookies", "I consent", "Close my account", "Deactivate account"),
        *("Leave group", "Leave this team", "Terminate plan", "Erase all data", "Enroll"),
        *("Register for this course", "Sign up for the workshop", "Request a refund", "Finalise"),
        *("Remit", "Wire money"),
    ],
)
def test_the_browser_asks_before_pressing(name: str) -> None:
    assert Element(name).risky


@pytest.mark.parametrize(
    "name",
    [
        *("자세히 보기", "다음", "예약 안내", "로그인", "장바구니"),
        *("What to do in order to win", "Check out our blog", "Leave a comment", "Acceptable use"),
        *("Registered nurses", "Cancellations", "Request-response model", "Feature request"),
        *("Sign up", "Wire cutters", "Read more", "Next", "Close", "Consenting adults"),
    ],
)
def test_the_browser_presses_what_only_looks(name: str) -> None:
    assert not Element(name).risky


@pytest.mark.parametrize(
    "text",
    [
        *("비밀번호 알려줘", "카드 번호 저장해", "병원 예약", "여권 만료일", "처방전", "계좌 이체"),
        *("my password", "SSN", "social security", "the door passcode", "PIN number is 1234"),
        *("my bank account", "account number 123", "routing number", "credit card number", "IBAN"),
        *("my checking account", "renew my passport", "passport를 갱신해", "national ID"),
        *("I was diagnosed with asthma", "the diagnosis", "a hospital visit", "the clinic called"),
        *(
            "doctor's appointment on Friday",
            "book a doctor’s appointment",
            "refill my prescription",
        ),
        *("what my doctor said", "what was prescribed"),
    ],
)
def test_sensitive_words_keep_a_text_local(text: str) -> None:
    assert SENSITIVE.search(text)
    assert RuleRouterAdapter().decide(text).privacy == "sensitive"


@pytest.mark.parametrize(
    "text",
    [
        *("오늘 날씨 어때", "보고서 요약해줘", "카드 게임 추천해줘"),
        *("Diagnose this network problem", "clinical trials", "hospitality jobs", "a new account"),
        *("I'm checking account settings", "Doctor Who", "a business card", "pin this message"),
        *("national ideas", "a passing grade", "a prescriptive rule"),
    ],
)
def test_ordinary_words_are_not_sensitive(text: str) -> None:
    assert not SENSITIVE.search(text)


@pytest.mark.parametrize(
    "text",
    [
        *("할 일 보여줘", "일정 알려줘", "회의 추가해 줘", "과제 뭐 있어", "그거 지워줘"),
        *("my tasks", "events today", "What's due tomorrow?", "due to-dos", "anything overdue?"),
        *("my homework", "the first assignment", "my to-do list", "any appointments?"),
        *("Add milk", "Please move it to Friday", "Can you delete that?", "Thanks. Change it to 3"),
        *("Reschedule lunch", "due를 바꾸기"),
    ],
)
def test_requests_about_tasks_and_events_need_tools(text: str) -> None:
    assert RuleRouterAdapter().decide(text).needs_tools


@pytest.mark.parametrize(
    "text",
    [
        *("안녕", "고마워", "오늘 날씨 어때"),
        *("The delay was due to rain", "due diligence", "in due time", "with all due respect"),
        *("climate change", "a chess move", "What does it add up to?", "Will it eventually work?"),
        *("What to do in Seoul", "Do I look registered?", "an address"),
    ],
)
def test_ordinary_words_need_no_tools(text: str) -> None:
    assert not RuleRouterAdapter().decide(text).needs_tools


@pytest.mark.parametrize(
    "text",
    [
        *("코드 짜줘", "버그 찾아줘", "두 방법을 비교해줘", "논문 요약", "이 식을 증명해"),
        *("Write code for it", "Fix this bug", "debugging", "Prove it", "a proof that 2 is prime"),
        *("Compare the two", "a comparison", "an analysis of sales", "Analyze it", "my thesis"),
        *("Summarize this paper", "research papers", "Design a schema", "system design"),
    ],
)
def test_hard_requests_go_to_the_strong_tier(text: str) -> None:
    assert RuleRouterAdapter().decide(text).target_tier == "strong_cloud"


@pytest.mark.parametrize(
    "text",
    [
        *("안녕", "저녁 뭐 먹지"),
        *("Improve this sentence", "Did they approve?", "proof of payment", "waterproof shoes"),
        *("paper towels", "I like the design", "ladybugs", "hypothesis", "incomparable"),
    ],
)
def test_ordinary_words_are_not_hard(text: str) -> None:
    assert RuleRouterAdapter().decide(text).target_tier == "fast_local"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("SSN 536-90-4399", "ssn"),
        ("ssn: 536 90 4399.", "ssn"),
        ("call (415) 555-2671 now", "phone"),
        ("call (415)555-2671", "phone"),
        ("415-555-2671", "phone"),
        ("415.555.2671", "phone"),
        ("415 555 2671", "phone"),
        ("+1 415 555 2671", "phone"),
        ("+14155552671", "phone"),
        ("1-800-555-0199", "phone"),
        ("휴대폰 010-1234-5678", "phone"),
        ("+82 10-1234-5678", "phone"),
    ],
)
def test_american_numbers_are_masked_too(text: str, kind: str) -> None:
    out, kinds = redact(text)
    assert kinds == [kind]
    assert not any(part in out for part in ("4399", "2671", "0199", "5678"))


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-25 14:00-15:30",
        "12-25-2026",
        "사업자 123-45-67890",
        "계좌 110-123-456789",
        "02-555-1234",
        "192.168.101.1234",
        "주문 2026-1225-0001",
        "1766620800",
        "4155552671",
        "000-12-3456, 666-12-3456, 912-34-5678, 123-00-4567, 123-45-0000",
        "115-555-2671, 415-155-2671",
        "0.415.555.2671",
    ],
)
def test_other_numbers_stay(text: str) -> None:
    assert redact(text) == (text, [])


def test_many_empty_lines_do_not_slow_the_rules_down() -> None:
    started = time.perf_counter()
    assert not TOOLISH.search("a" + "\n" * 50_000 + "x")  # was quadratic
    assert time.perf_counter() - started < 2
    assert TOOLISH.search("Hello.\n\n  add milk")
