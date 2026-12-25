"""Canvas LMS and GitHub connectors against httpx MockTransport fakes: no network, the
token checked on every request, GET only, no redirects followed."""

import json
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from argos import connectors, i18n
from argos.config import Settings
from argos.connectors import ConnectorError, JsonApi
from argos.github_sync import github_client
from argos.lms_canvas import canvas_client
from argos.main import create_app

API = "/api/v1"
LMS = "https://lms.school.example"
TOKEN = "canvas-token-123"

Handler = Callable[[httpx2.Request], httpx2.Response]


class Recorder:
    """A MockTransport that answers from `routes` (path → JSON) and records requests."""

    def __init__(self, routes: dict[str, Any], token: str) -> None:
        self.routes = routes
        self.token = token
        self.seen: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.seen.append(request)
        assert request.method == "GET"
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return httpx2.Response(401)
        answer = self.routes.get(request.url.path)
        if callable(answer):
            handler: Handler = answer  # pyright: ignore
            return handler(request)
        if answer is None:
            return httpx2.Response(404)
        return httpx2.Response(200, json=answer)


def wait_idle(client: TestClient, key: str) -> dict[str, Any]:
    for _ in range(500):
        found = next(c for c in client.get(f"{API}/connectors").json() if c["key"] == key)
        if not found["running"] and found["status"]["state"] != "syncing":
            return found
        time.sleep(0.01)
    raise AssertionError("sync never finished")


def sync(client: TestClient, key: str) -> dict[str, Any]:
    wait_idle(client, key)
    assert client.post(f"{API}/connectors/{key}/sync").status_code == 202
    return wait_idle(client, key)


@pytest.fixture
def app(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    application = create_app(settings)
    with TestClient(application) as client:
        yield application, client


def use(application: Any, key: str, recorder: Recorder) -> None:
    module = application.state.connectors.module(key)
    make = canvas_client if key == "canvas" else github_client

    def factory(url: str, token: str) -> JsonApi:
        api = make(url, token)
        api._http._transport = httpx2.MockTransport(recorder)  # pyright: ignore[reportPrivateUsage]
        return api

    module.client_factory = factory


def space(client: TestClient, name: str) -> dict[str, Any]:
    return client.post(f"{API}/spaces", json={"name": name, "slug": name.lower()}).json()


# Canvas ----------------------------------------------------------------------------------


def canvas_routes() -> dict[str, Any]:
    return {
        "/api/v1/users/self": {"id": 1, "name": "학생"},
        "/api/v1/courses": [
            {"id": 101, "name": "알고리즘"},
            {"id": 102, "name": "운영체제"},
            {"id": 103, "name": "지난 과목", "access_restricted_by_date": True},
        ],
        "/api/v1/courses/101/assignments": [
            {
                "id": 9,
                "name": "과제 1",
                "due_at": "2026-12-20T14:59:00Z",
                "description": "<p>정렬 <b>구현</b></p><script>x()</script>",
                "html_url": f"{LMS}/courses/101/assignments/9",
            }
        ],
        "/api/v1/announcements": [
            {"id": 5, "title": "휴강", "message": "<p>다음 주 휴강</p>", "html_url": f"{LMS}/a/5"}
        ],
    }


def test_canvas_lists_courses_then_brings_mapped_ones_in(app: tuple[Any, TestClient]) -> None:
    application, client = app
    recorder = Recorder(canvas_routes(), TOKEN)
    use(application, "canvas", recorder)
    response = client.patch(
        f"{API}/connectors/canvas",
        json={"enabled": True, "secret": TOKEN, "settings": {"url": "lms.school.example/x"}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["url"] == LMS
    first = wait_idle(client, "canvas")
    assert first["status"]["state"] == "ok", first["status"]
    assert first["status"]["account"] == "학생"
    assert first["status"]["courses"] == [
        {"id": "101", "name": "알고리즘"},
        {"id": "102", "name": "운영체제"},
    ]
    assert client.get(f"{API}/tasks").json() == []  # nothing mapped yet

    algo = space(client, "Algo")
    client.patch(
        f"{API}/connectors/canvas", json={"settings": {"course_spaces": {"101": algo["id"]}}}
    )
    sync(client, "canvas")
    (task,) = client.get(f"{API}/tasks").json()
    assert task["title"] == "과제 1" and task["space_id"] == algo["id"]
    assert task["due_at"].startswith("2026-12-20T14:59:00")
    assert task["notes"].startswith("정렬 구현") and "x()" not in task["notes"]
    messages = client.get(f"{API}/spaces/{algo['id']}/messages").json()
    assert [m["role"] for m in messages] == ["system"]
    assert messages[0]["body"].startswith("[공지 · 알고리즘] 휴강")
    # GET only, only to the LMS under /api/v1/, the token on every request.
    assert {r.url.host for r in recorder.seen} == {"lms.school.example"}
    assert all(r.url.path.startswith("/api/v1/") for r in recorder.seen)
    announcement = next(r for r in recorder.seen if r.url.path == "/api/v1/announcements")
    assert announcement.url.params["context_codes[]"] == "course_101"

    # Again: nothing new; then the teacher moves the deadline.
    log = len(client.get(f"{API}/events-log").json())
    sync(client, "canvas")
    assert len(client.get(f"{API}/events-log").json()) == log
    recorder.routes["/api/v1/courses/101/assignments"][0]["due_at"] = "2026-12-22T14:59:00Z"
    client.patch(f"{API}/tasks/{task['id']}", json={"status": "in_progress"})
    sync(client, "canvas")
    (task,) = client.get(f"{API}/tasks").json()
    assert task["due_at"].startswith("2026-12-22") and task["status"] == "in_progress"
    entry = client.get(f"{API}/events-log", params={"object_type": "task"}).json()[0]
    assert entry["actor"] == "connector:canvas"
    assert TOKEN not in json.dumps(client.get(f"{API}/connectors").json())


def test_canvas_never_follows_redirects_or_pages_elsewhere(app: tuple[Any, TestClient]) -> None:
    application, client = app
    routes = canvas_routes()
    routes["/api/v1/courses"] = lambda _r: httpx2.Response(  # pyright: ignore[reportUnknownLambdaType]
        200,
        json=[{"id": 101, "name": "알고리즘"}],
        headers={"Link": '<https://evil.example/api/v1/courses?page=2>; rel="next"'},
    )
    recorder = Recorder(routes, TOKEN)
    use(application, "canvas", recorder)
    client.patch(
        f"{API}/connectors/canvas",
        json={"enabled": True, "secret": TOKEN, "settings": {"url": LMS}},
    )
    status = wait_idle(client, "canvas")["status"]
    assert status["state"] == "error" and "허용된 주소" in status["last_error"]
    assert {r.url.host for r in recorder.seen} == {"lms.school.example"}

    routes["/api/v1/courses"] = lambda _r: httpx2.Response(  # pyright: ignore[reportUnknownLambdaType]
        302, headers={"Location": "https://evil.example/steal"}
    )
    status = sync(client, "canvas")["status"]
    assert status["state"] == "error" and "따라가지 않았어요" in status["last_error"]
    assert {r.url.host for r in recorder.seen} == {"lms.school.example"}


def test_a_wrong_token_is_an_error_to_show(app: tuple[Any, TestClient]) -> None:
    application, client = app
    use(application, "canvas", Recorder(canvas_routes(), "the-right-one"))
    client.patch(
        f"{API}/connectors/canvas",
        json={"enabled": True, "secret": TOKEN, "settings": {"url": LMS}},
    )
    status = wait_idle(client, "canvas")["status"]
    assert status["last_error"] == "토큰이 맞지 않거나 권한이 없어요"


def test_lms_address_must_be_https(app: tuple[Any, TestClient]) -> None:
    _, client = app
    response = client.patch(
        f"{API}/connectors/canvas", json={"settings": {"url": "http://lms.school.example"}}
    )
    assert response.status_code == 422 and response.json()["code"] == "connector_url"


async def test_json_api_refuses_other_paths_before_sending() -> None:
    seen: list[httpx2.Request] = []
    api = JsonApi(
        LMS,
        "/api/v1/",
        {},
        transport=httpx2.MockTransport(lambda r: seen.append(r) or httpx2.Response(200, json={})),
    )  # type: ignore[func-returns-value]
    with pytest.raises(ConnectorError):
        await api.get("/login/oauth")
    assert seen == []
    await api.aclose()


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/../login/oauth",
        "/api/v1/courses/../../login",
        "/api/v1/%2e%2e/login",
        "/api/v1/%2E%2E/login",
        "/api/v1/%252e%252e/login",
        "/api/v1/courses%2F..%2F..%2Flogin",
        "/api/v1//evil.example/x",
        "/api/v1/courses/./1",
        "/api/v1\\..\\login",
    ],
)
async def test_json_api_refuses_paths_that_escape_the_prefix(path: str) -> None:
    seen: list[httpx2.Request] = []
    api = JsonApi(
        LMS,
        "/api/v1/",
        {},
        transport=httpx2.MockTransport(lambda r: seen.append(r) or httpx2.Response(200, json=[])),
    )  # type: ignore[func-returns-value]
    with pytest.raises(ConnectorError):
        await api.get(path)
    with pytest.raises(ConnectorError):
        await api.pages(path)
    assert seen == []
    await api.aclose()


async def test_json_api_refuses_a_next_link_that_climbs_out() -> None:
    seen: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        nxt = f'<{LMS}/api/v1/courses/%2e%2e/%2e%2e/login?page=2>; rel="next"'
        return httpx2.Response(200, json=[{"id": 1}], headers={"Link": nxt})

    api = JsonApi(LMS, "/api/v1/", {}, transport=httpx2.MockTransport(handle))
    with pytest.raises(ConnectorError, match="허용된 주소"):
        await api.pages("/api/v1/courses")
    assert [r.url.path for r in seen] == ["/api/v1/courses"]
    await api.aclose()


# GitHub ----------------------------------------------------------------------------------

GH_TOKEN = "ghp_secret"


def github_routes() -> dict[str, Any]:
    return {
        "/user": {"login": "octo"},
        "/issues": [
            {
                "id": 1,
                "number": 7,
                "title": "버그 고치기",
                "html_url": "https://github.com/o/r/issues/7",
                "repository": {"full_name": "o/r"},
            }
        ],
        "/search/issues": {
            "total_count": 1,
            "incomplete_results": False,
            "items": [
                {
                    "id": 2,
                    "number": 8,
                    "title": "새 기능",
                    "html_url": "https://github.com/o/r/pull/8",
                    "repository_url": "https://api.github.com/repos/o/r",
                }
            ],
        },
        "/notifications": [
            {
                "id": "n1",
                "updated_at": "2026-12-06T00:00:00Z",
                "reason": "mention",
                "subject": {"title": "질문 있어요"},
                "repository": {"full_name": "o/r"},
            }
        ],
    }


def test_github_assigned_and_review_requests_become_tasks(app: tuple[Any, TestClient]) -> None:
    application, client = app
    recorder = Recorder(github_routes(), GH_TOKEN)
    use(application, "github", recorder)
    dev = space(client, "Dev")
    refused = client.patch(f"{API}/connectors/github", json={"enabled": True, "secret": GH_TOKEN})
    assert refused.status_code == 422 and refused.json()["code"] == "connector_incomplete"
    response = client.patch(
        f"{API}/connectors/github",
        json={"enabled": True, "secret": GH_TOKEN, "settings": {"space_id": dev["id"]}},
    )
    assert response.status_code == 200, response.text
    status = wait_idle(client, "github")["status"]
    assert status["state"] == "ok" and status["account"] == "octo"
    tasks = {t["title"]: t for t in client.get(f"{API}/tasks").json()}
    assert set(tasks) == {"버그 고치기", "새 기능"}
    assert tasks["새 기능"]["notes"].startswith("리뷰 요청 · o/r#8")
    (notice,) = client.get(f"{API}/spaces/{dev['id']}/messages").json()
    assert notice["body"] == "[GitHub · o/r] 질문 있어요 (mention)"
    assert {r.url.host for r in recorder.seen} == {"api.github.com"}
    assert all(r.headers["X-GitHub-Api-Version"] == "2022-11-28" for r in recorder.seen)

    # Closed upstream → done; reopened → todo again; notices are not repeated.
    recorder.routes["/issues"] = []
    sync(client, "github")
    tasks = {t["title"]: t for t in client.get(f"{API}/tasks").json()}
    assert tasks["버그 고치기"]["status"] == "done" and tasks["새 기능"]["status"] == "todo"
    recorder.routes["/issues"] = github_routes()["/issues"]
    sync(client, "github")
    tasks = {t["title"]: t for t in client.get(f"{API}/tasks").json()}
    assert tasks["버그 고치기"]["status"] == "todo"
    assert len(client.get(f"{API}/spaces/{dev['id']}/messages").json()) == 1


def test_a_new_language_is_no_change_outside(app: tuple[Any, TestClient]) -> None:
    application, client = app
    recorder = Recorder(github_routes(), GH_TOKEN)
    use(application, "github", recorder)
    settings = {"space_id": space(client, "Dev")["id"]}
    client.patch(
        f"{API}/connectors/github",
        json={"enabled": True, "secret": GH_TOKEN, "settings": settings},
    )
    wait_idle(client, "github")
    task = next(t for t in client.get(f"{API}/tasks").json() if t["title"] == "새 기능")
    mine = {"title": "내가 바꾼 제목", "notes": "내 메모"}
    client.patch(f"{API}/tasks/{task['id']}", json=mine)

    i18n.set_language("en")
    more = {**github_routes()["/search/issues"]["items"][0], "id": 3, "number": 9, "title": "New"}
    recorder.routes["/search/issues"]["items"].append(more)
    recorder.routes["/search/issues"]["total_count"] = 2
    counts = sync(client, "github")["status"]["counts"]
    assert (counts["created"], counts["updated"]) == (1, 0)
    tasks = {t["title"]: t for t in client.get(f"{API}/tasks").json()}
    assert tasks["내가 바꾼 제목"]["notes"] == "내 메모"
    assert tasks["New"]["notes"].startswith("Review request · o/r#9")
    i18n.set_language("ko")
    assert sync(client, "github")["status"]["counts"]["updated"] == 0


def test_a_new_language_leaves_an_unnamed_assignment_alone(app: tuple[Any, TestClient]) -> None:
    application, client = app
    routes = canvas_routes()
    routes["/api/v1/courses/101/assignments"][0]["name"] = None
    use(application, "canvas", Recorder(routes, TOKEN))
    settings = {"url": LMS, "course_spaces": {"101": space(client, "Algo")["id"]}}
    client.patch(
        f"{API}/connectors/canvas", json={"enabled": True, "secret": TOKEN, "settings": settings}
    )
    wait_idle(client, "canvas")
    assert [t["title"] for t in client.get(f"{API}/tasks").json()] == ["과제"]
    i18n.set_language("en")
    assert sync(client, "canvas")["status"]["counts"]["updated"] == 0


def test_an_assignment_named_like_our_own_words_keeps_the_users_edits(
    app: tuple[Any, TestClient],
) -> None:
    application, client = app
    routes = canvas_routes()
    routes["/api/v1/courses/101/assignments"][0]["name"] = "Untitled assignment"
    use(application, "canvas", Recorder(routes, TOKEN))
    settings = {"url": LMS, "course_spaces": {"101": space(client, "Algo")["id"]}}
    with pytest.MonkeyPatch.context() as before:  # 0.4.6 hashed the title as it is
        before.setattr(connectors, "OWN_WORDS", {})
        client.patch(
            f"{API}/connectors/canvas",
            json={"enabled": True, "secret": TOKEN, "settings": settings},
        )
        wait_idle(client, "canvas")
    (task,) = client.get(f"{API}/tasks").json()
    client.patch(f"{API}/tasks/{task['id']}", json={"title": "Essay for Kim"})
    assert sync(client, "canvas")["status"]["counts"]["updated"] == 0
    assert [t["title"] for t in client.get(f"{API}/tasks").json()] == ["Essay for Kim"]


def test_github_enterprise_stays_under_its_api_path() -> None:
    api = github_client("https://ghe.example.com/api/v3", "t")
    assert (api.origin, api.prefix) == ("https://ghe.example.com", "/api/v3/")


def test_github_closes_nothing_from_a_partial_listing(app: tuple[Any, TestClient]) -> None:
    application, client = app
    routes = github_routes()
    recorder = Recorder(routes, GH_TOKEN)
    use(application, "github", recorder)
    dev = space(client, "Dev")
    client.patch(
        f"{API}/connectors/github",
        json={"enabled": True, "secret": GH_TOKEN, "settings": {"space_id": dev["id"]}},
    )
    assert wait_idle(client, "github")["status"]["state"] == "ok"
    assert {t["status"] for t in client.get(f"{API}/tasks").json()} == {"todo"}

    # Issues: more pages than the cap, none of them listing issue 7.
    def endless(request: httpx2.Request) -> httpx2.Response:
        page = int(request.url.params.get("page", "1"))
        link = f'<https://api.github.com/issues?page={page + 1}>; rel="next"'
        return httpx2.Response(200, json=[], headers={"Link": link})

    routes["/issues"] = endless
    # Search: GitHub says its results are incomplete (timed out), the PR missing.
    routes["/search/issues"] = {"total_count": 1, "incomplete_results": True, "items": []}
    status = sync(client, "github")["status"]
    assert status["state"] == "ok", status
    assert {t["status"] for t in client.get(f"{API}/tasks").json()} == {"todo"}

    # Search with more results than one page: still not the full set.
    routes["/search/issues"] = {"total_count": 150, "incomplete_results": False, "items": []}
    sync(client, "github")
    assert {t["status"] for t in client.get(f"{API}/tasks").json()} == {"todo"}

    # An error in the middle of the pages: the sync fails, nothing is closed.
    def broken(request: httpx2.Request) -> httpx2.Response:
        if request.url.params.get("page") == "2":
            return httpx2.Response(502)
        link = '<https://api.github.com/issues?page=2>; rel="next"'
        return httpx2.Response(200, json=[], headers={"Link": link})

    routes["/issues"] = broken
    routes["/search/issues"] = {"total_count": 0, "incomplete_results": False, "items": []}
    assert sync(client, "github")["status"]["state"] == "error"
    assert {t["status"] for t in client.get(f"{API}/tasks").json()} == {"todo"}

    # A clean, complete listing does close them.
    routes["/issues"] = []
    sync(client, "github")
    assert {t["status"] for t in client.get(f"{API}/tasks").json()} == {"done"}
