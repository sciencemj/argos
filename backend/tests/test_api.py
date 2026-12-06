from typing import Any

from fastapi.testclient import TestClient


def _space(client: TestClient, slug: str = "algo") -> dict[str, Any]:
    response = client.post("/api/v1/spaces", json={"name": "알고리즘", "slug": slug})
    assert response.status_code == 201, response.text
    return response.json()


def _log(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    return client.get("/api/v1/events-log", params=params).json()


def test_health(client: TestClient) -> None:
    assert client.get("/api/v1/health").json()["status"] == "ok"


def test_empty_db_is_seeded_with_today_and_personal(client: TestClient) -> None:
    spaces = client.get("/api/v1/spaces").json()
    assert [(s["slug"], s["kind"]) for s in spaces] == [
        ("today", "system"),
        ("personal", "personal"),
    ]
    today = spaces[0]["id"]
    assert client.delete(f"/api/v1/spaces/{today}").status_code == 422


def test_seed_runs_only_once(client: TestClient, settings: Any) -> None:
    from argos.main import create_app

    with TestClient(create_app(settings)) as again:
        assert len(again.get("/api/v1/spaces").json()) == 2


def test_space_crud_and_conflicts(client: TestClient) -> None:
    space = _space(client)
    assert client.post("/api/v1/spaces", json={"name": "x", "slug": "algo"}).status_code == 409
    assert (
        client.post("/api/v1/spaces", json={"name": "x", "slug": "a", "kind": "system"}).status_code
        == 422
    )
    slugs = [s["slug"] for s in client.get("/api/v1/spaces").json()]
    assert slugs == ["today", "personal", "algo"]  # new spaces go last
    patched = client.patch(f"/api/v1/spaces/{space['id']}", json={"name": "자료구조"}).json()
    assert patched["name"] == "자료구조"
    assert client.patch(f"/api/v1/spaces/{space['id']}", json={"name": None}).status_code == 422

    task = client.post("/api/v1/tasks", json={"space_id": space["id"], "title": "과제"}).json()
    # A space that still holds tasks is not deleted (nothing would be undoable).
    assert client.delete(f"/api/v1/spaces/{space['id']}").status_code == 409
    assert client.delete(f"/api/v1/tasks/{task['id']}").status_code == 204
    assert client.delete(f"/api/v1/spaces/{space['id']}").status_code == 204
    assert client.patch(f"/api/v1/spaces/{space['id']}", json={"name": "x"}).status_code == 404


def test_task_crud(client: TestClient) -> None:
    space = _space(client)
    body = {"space_id": space["id"], "title": "보고서", "due_at": "2026-12-10T09:00:00+09:00"}
    task = client.post("/api/v1/tasks", json=body).json()
    assert task["status"] == "todo"
    stored = client.get("/api/v1/tasks").json()[0]["due_at"]
    assert stored.startswith("2026-12-10T00:00:00")  # stored as UTC
    assert (
        client.post("/api/v1/tasks", json={**body, "due_at": "2026-12-10T09:00:00"}).status_code
        == 422
    )
    assert client.post("/api/v1/tasks", json={**body, "space_id": "nope"}).status_code == 409

    moved = client.patch(f"/api/v1/tasks/{task['id']}", json={"status": "in_progress"}).json()
    assert moved["status"] == "in_progress"
    assert client.patch(f"/api/v1/tasks/{task['id']}", json={"status": "later"}).status_code == 422
    assert [
        t["id"] for t in client.get("/api/v1/tasks", params={"space_id": space["id"]}).json()
    ] == [task["id"]]
    assert client.get("/api/v1/tasks", params={"space_id": "other"}).json() == []


def test_events_timed_and_all_day(client: TestClient) -> None:
    space = _space(client)
    timed = {
        "space_id": space["id"],
        "title": "수업",
        "starts_at": "2026-12-07T10:00:00+09:00",
        "ends_at": "2026-12-07T11:30:00+09:00",
        "rrule": "FREQ=WEEKLY",
        "exdates": ["2026-12-14T01:00:00+00:00"],
    }
    created = client.post("/api/v1/events", json=timed)
    assert created.status_code == 201, created.text
    assert created.json()["exdates"] == ["2026-12-14T01:00:00+00:00"]

    all_day = {
        "space_id": space["id"],
        "title": "방학",
        "start_date": "2026-12-20",
        "end_date": "2026-12-21",
    }
    assert client.post("/api/v1/events", json=all_day).status_code == 201

    both = {**timed, "start_date": "2026-12-07"}
    assert client.post("/api/v1/events", json=both).status_code == 422
    neither = {"space_id": space["id"], "title": "x"}
    assert client.post("/api/v1/events", json=neither).status_code == 422
    backwards = {**timed, "ends_at": "2026-12-07T09:00:00+09:00"}
    assert client.post("/api/v1/events", json=backwards).status_code == 422
    assert len(client.get("/api/v1/events").json()) == 2


def test_every_write_is_logged_with_before_and_after(client: TestClient) -> None:
    space = _space(client)
    task = client.post("/api/v1/tasks", json={"space_id": space["id"], "title": "a"}).json()
    client.patch(f"/api/v1/tasks/{task['id']}", json={"title": "b"})
    client.patch(f"/api/v1/tasks/{task['id']}", json={"title": "b"})  # no change: no entry
    client.delete(f"/api/v1/tasks/{task['id']}")

    entries = _log(client, object_type="task")
    assert [e["kind"] for e in entries] == ["object.deleted", "object.updated", "object.created"]
    deleted, updated, created = entries
    assert created["before_json"] is None and created["after_json"]["title"] == "a"
    assert updated["before_json"]["title"] == "a" and updated["after_json"]["title"] == "b"
    assert deleted["before_json"]["title"] == "b" and deleted["after_json"] is None
    assert {e["actor"] for e in entries} == {"user"}
    assert {
        e["actor"] for e in _log(client, object_type="space") if e["object_id"] != space["id"]
    } == {"system"}


def test_replay_after_seq_is_oldest_first(client: TestClient) -> None:
    newest = _log(client)
    space = _space(client)
    replay = _log(client, after_seq=newest[0]["seq"])
    assert [e["object_id"] for e in replay] == [space["id"]]
    seqs = [e["seq"] for e in _log(client, after_seq=0)]
    assert seqs == sorted(seqs)


def test_undo_create_update_delete(client: TestClient) -> None:
    space = _space(client)
    task = client.post("/api/v1/tasks", json={"space_id": space["id"], "title": "a"}).json()
    client.patch(f"/api/v1/tasks/{task['id']}", json={"title": "b", "status": "done"})

    updated = _log(client, object_type="task")[0]
    undone = client.post(f"/api/v1/events-log/{updated['id']}/undo").json()
    assert undone["undone_at"] is not None
    restored = client.get("/api/v1/tasks").json()[0]
    assert (restored["title"], restored["status"]) == ("a", "todo")
    assert client.post(f"/api/v1/events-log/{updated['id']}/undo").status_code == 409

    client.delete(f"/api/v1/tasks/{task['id']}")
    deleted = _log(client, object_type="task")[0]
    assert client.post(f"/api/v1/events-log/{deleted['id']}/undo").status_code == 200
    back = client.get("/api/v1/tasks").json()
    assert [(t["id"], t["title"], t["created_at"]) for t in back] == [
        (task["id"], "a", task["created_at"])
    ]

    created = _log(client, object_type="task")[-1]
    assert created["kind"] == "object.created"
    assert client.post(f"/api/v1/events-log/{created['id']}/undo").status_code == 200
    assert client.get("/api/v1/tasks").json() == []


def test_undo_refuses_when_object_changed_since(client: TestClient) -> None:
    space = _space(client)
    task = client.post("/api/v1/tasks", json={"space_id": space["id"], "title": "a"}).json()
    created = _log(client, object_type="task")[0]
    client.patch(f"/api/v1/tasks/{task['id']}", json={"title": "b"})
    assert client.post(f"/api/v1/events-log/{created['id']}/undo").status_code == 409
    assert client.get("/api/v1/tasks").json()[0]["title"] == "b"
    assert _log(client, object_type="task")[-1]["undone_at"] is None


def test_undo_can_be_undone(client: TestClient) -> None:
    space = _space(client)
    task = client.post("/api/v1/tasks", json={"space_id": space["id"], "title": "a"}).json()
    client.patch(f"/api/v1/tasks/{task['id']}", json={"title": "b"})
    client.post(f"/api/v1/events-log/{_log(client)[0]['id']}/undo")
    redo = _log(client)[0]
    assert redo["kind"] == "object.updated" and redo["after_json"]["title"] == "a"
    client.post(f"/api/v1/events-log/{redo['id']}/undo")
    assert client.get("/api/v1/tasks").json()[0]["title"] == "b"


def test_undo_unknown_entry(client: TestClient) -> None:
    assert client.post("/api/v1/events-log/nope/undo").status_code == 404


def test_writes_are_broadcast_over_websocket(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        space = _space(client)
        message = ws.receive_json()
    assert message["type"] == "object.created"
    assert message["object_type"] == "space"
    assert message["object_id"] == space["id"]
    assert message["data"]["slug"] == "algo"
    assert message["seq"] == _log(client)[0]["seq"]


def test_event_rejects_mixed_timed_and_all_day_fields(client: TestClient) -> None:
    space = _space(client)
    base = {"space_id": space["id"], "title": "x"}
    for body in (
        {**base, "starts_at": "2026-12-07T10:00:00+09:00", "end_date": "2026-12-08"},
        {**base, "start_date": "2026-12-07", "ends_at": "2026-12-07T11:00:00+09:00"},
        {**base, "ends_at": "2026-12-07T11:00:00+09:00"},
    ):
        response = client.post("/api/v1/events", json=body)
        assert response.status_code == 422, body
    timed = client.post(
        "/api/v1/events", json={**base, "starts_at": "2026-12-07T10:00:00+09:00"}
    ).json()
    # A patch that would leave the event both timed and all day is refused too.
    response = client.patch(f"/api/v1/events/{timed['id']}", json={"start_date": "2026-12-07"})
    assert response.status_code == 422
    assert response.json()["code"] == "event_mixed"


def test_event_exdates_are_validated_and_normalized(client: TestClient) -> None:
    space = _space(client)
    timed = {"space_id": space["id"], "title": "수업", "starts_at": "2026-12-07T10:00:00+09:00"}
    body = {**timed, "exdates": ["20261214T010000Z", "2026-12-21T10:00:00+09:00"]}
    created = client.post("/api/v1/events", json=body)
    assert created.status_code == 201, created.text
    stored = client.get("/api/v1/events").json()[0]["exdates"]
    assert stored == ["2026-12-14T01:00:00+00:00", "2026-12-21T01:00:00+00:00"]

    all_day = {"space_id": space["id"], "title": "휴일", "start_date": "2026-12-07"}
    created = client.post("/api/v1/events", json={**all_day, "exdates": ["20261214", "2026-12-21"]})
    assert created.status_code == 201, created.text

    for bad in (["tomorrow"], ["2026-13-01"], ["2026-12-14T10:00:00"], ["20261214T0100"]):
        assert client.post("/api/v1/events", json={**timed, "exdates": bad}).status_code == 422
    # A date exdate on a timed series (or the reverse) does not match the event kind.
    mismatch = client.post("/api/v1/events", json={**timed, "exdates": ["2026-12-14"]})
    assert (mismatch.status_code, mismatch.json()["code"]) == (422, "event_exdate")


def test_errors_carry_a_stable_code(client: TestClient) -> None:
    space = _space(client)
    duplicate = client.post("/api/v1/spaces", json={"name": "x", "slug": "algo"})
    assert duplicate.json()["code"] == "duplicate"
    client.post("/api/v1/tasks", json={"space_id": space["id"], "title": "a"})
    in_use = client.delete(f"/api/v1/spaces/{space['id']}")
    assert (in_use.status_code, in_use.json()["code"]) == (409, "foreign_key")
    missing = client.patch("/api/v1/tasks/nope", json={"title": "x"})
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
