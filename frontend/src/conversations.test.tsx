import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { chat, doneRun, spaces } from "./fixtures";
import { pickOption } from "./test-select";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/approvals": [],
  "GET /api/v1/tasks": [],
  "GET /api/v1/events": [],
  "GET /api/v1/runs": [doneRun],
};

const threads = [
  { id: "t1", title: "시험 계획", last_at: "2026-12-23T00:00:00Z" },
];
const inThread = {
  ...chat[0],
  id: "t1",
  thread_id: "t1",
  body: "시험 계획 세우자",
};

test("switches conversations and starts a new one", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/threads": threads,
    "GET /api/v1/spaces/s-algo/messages": (request: Request) =>
      new URL(request.url).searchParams.get("thread") ? [inThread] : chat,
    "POST /api/v1/spaces/s-algo/messages": {
      message: { ...inThread, id: "t2", thread_id: "t2", body: "새 주제" },
      run: doneRun,
    },
  });
  const { router } = renderApp("/s/s-algo");
  expect(await screen.findByText("추가했어요")).toBeInTheDocument();
  await screen.findByRole("button", { name: "대화" });
  await pickOption("대화", "시험 계획");
  expect(await screen.findByText("시험 계획 세우자")).toBeInTheDocument();
  expect(router.state.location.search).toBe("?c=t1");

  fireEvent.click(screen.getByRole("button", { name: "새 대화" }));
  expect(router.state.location.search).toBe("?c=new");
  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "새 주제" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await vi.waitFor(() => expect(router.state.location.search).toBe("?c=t2"));
  const sent = requests.find((r) => r.method === "POST");
  expect(await sent?.clone().json()).toMatchObject({
    body: "새 주제",
    new_thread: true,
  });
});
