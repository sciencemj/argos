import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { logEntry, runningJob, spaces } from "../fixtures";
import { renderApp, stubApi } from "../test-utils";

afterEach(() => vi.unstubAllGlobals());

test("activity lists jobs and the event log, and undoes an entry", async () => {
  const requests = stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [runningJob],
    "GET /api/v1/health": { status: "ok", version: "x" },
    "GET /api/v1/events-log": [logEntry],
    "POST /api/v1/events-log/e1/undo": {
      ...logEntry,
      undone_at: "2026-12-06T09:00:00+00:00",
    },
    "POST /api/v1/jobs/j1/cancel": { ...runningJob, status: "cancelled" },
  });
  renderApp("/activity");

  expect(await screen.findByText("caldav-sync")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "취소" }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.endsWith("/jobs/j1/cancel"))).toBe(true),
  );

  fireEvent.click(screen.getByRole("tab", { name: "감사 · 되돌리기 원장" }));
  expect((await screen.findAllByText("보고서 쓰기")).length).toBeGreaterThan(0);
  // An agent's write wears its badge; the user's own reads "나".
  expect(screen.getByText("나")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "되돌리기" }));
  await vi.waitFor(() =>
    expect(
      requests.some(
        (r) => r.method === "POST" && r.url.endsWith("/events-log/e1/undo"),
      ),
    ).toBe(true),
  );
});

test("a refused undo shows a Korean message, not the API's English detail", async () => {
  stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [],
    "GET /api/v1/health": { status: "ok", version: "x" },
    "GET /api/v1/events-log": [logEntry],
    "POST /api/v1/events-log/e1/undo": () =>
      Response.json(
        {
          detail: "the object changed since; undo the later changes first",
          code: "undo_stale",
        },
        { status: 409 },
      ),
  });
  renderApp("/activity?tab=ledger");
  fireEvent.click(await screen.findByRole("button", { name: "되돌리기" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "그 뒤에 바뀐 내용이 있어요. 나중 변경부터 되돌려 주세요.",
  );
  expect(screen.queryByText(/object changed/)).toBeNull();
});

test("the ledger shows what an agent changed and pages back", async () => {
  const agentEdit = {
    ...logEntry,
    id: "e2",
    seq: 51,
    kind: "object.updated",
    actor: "agent:claude",
    before_json: { title: "보고서", status: "todo", updated_at: "a" },
    after_json: { title: "보고서", status: "done", updated_at: "b" },
  };
  const page = Array.from({ length: 50 }, (_, i) => ({
    ...agentEdit,
    id: `e${100 + i}`,
    seq: 100 - i,
  }));
  const requests = stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [],
    "GET /api/v1/health": { status: "ok", version: "x" },
    "GET /api/v1/events-log": (r: Request) =>
      new URL(r.url).searchParams.get("before_seq") ? [logEntry] : page,
  });
  renderApp("/activity?tab=ledger");
  expect((await screen.findAllByText("claude")).length).toBeGreaterThan(0);
  // The diff shows only the field that changed.
  expect(screen.getAllByText("status")[0]).toBeInTheDocument();
  expect(screen.queryByText("updated_at")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "더 보기" }));
  expect((await screen.findAllByText("보고서 쓰기")).length).toBeGreaterThan(0);
  expect(
    requests.some(
      (r) => new URL(r.url).searchParams.get("before_seq") === "51",
    ),
  ).toBe(true);
});

test("Argos' own timers stay folded away and are not work", async () => {
  stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [
      runningJob,
      { ...runningJob, id: "j2", name: "mlx-idle", kind: "timer" },
    ],
  });
  renderApp("/activity");
  expect(await screen.findByText("시스템 타이머 1개")).toBeInTheDocument();
  expect(screen.getByText("mlx-idle")).not.toBeVisible();
  expect(screen.getAllByRole("button", { name: "취소" })).toHaveLength(1);
});
