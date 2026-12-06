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
  expect(await screen.findByText("보고서 쓰기")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "되돌리기" }));
  await vi.waitFor(() =>
    expect(
      requests.some(
        (r) => r.method === "POST" && r.url.endsWith("/events-log/e1/undo"),
      ),
    ).toBe(true),
  );

  fireEvent.click(screen.getByRole("button", { name: "취소" }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.endsWith("/jobs/j1/cancel"))).toBe(true),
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
  renderApp("/activity");
  fireEvent.click(await screen.findByRole("button", { name: "되돌리기" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "그 뒤에 바뀐 내용이 있어요. 나중 변경부터 되돌려 주세요.",
  );
  expect(screen.queryByText(/object changed/)).toBeNull();
});
