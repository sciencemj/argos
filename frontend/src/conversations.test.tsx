import { act, fireEvent, screen, within } from "@testing-library/react";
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
  { id: "default", title: "기본 대화", last_at: "2026-12-22T00:00:00Z" },
];
const inThread = {
  ...chat[0],
  id: "t1",
  thread_id: "t1",
  body: "시험 계획 세우자",
};
const started = { ...inThread, id: "t2", thread_id: "t2", body: "새 주제" };

/** The chat endpoints of #algo, answering by conversation. */
const algo = {
  ...base,
  "GET /api/v1/spaces/s-algo/threads": threads,
  "GET /api/v1/spaces/s-algo/messages": (request: Request) =>
    ({ t1: [inThread], t2: [started], default: chat })[
      new URL(request.url).searchParams.get("thread") ?? ""
    ] ?? [],
  "GET /api/v1/messages/t1": inThread,
  "POST /api/v1/spaces/s-algo/messages": { message: started, run: doneRun },
};

const say = (text: string) => {
  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: "Enter" });
};
const posts = (requests: Request[]) =>
  Promise.all(
    requests
      .filter((r) => r.method === "POST" && r.url.endsWith("/messages"))
      .map((r) => r.clone().json()),
  );

test("opens on a new conversation; the earlier ones stay in the menu", async () => {
  const requests = stubApi(algo);
  renderApp("/s/s-algo", { fresh: true });
  const recent = await screen.findByRole("region", { name: "지난 대화" });
  expect(screen.queryByText("추가했어요")).not.toBeInTheDocument();
  expect(requests.some((r) => r.method === "POST")).toBe(false); // nothing saved yet

  fireEvent.click(within(recent).getByRole("button", { name: /시험 계획/ }));
  expect(await screen.findByText("시험 계획 세우자")).toBeInTheDocument();
  await pickOption("대화", "기본 대화");
  expect(await screen.findByText("추가했어요")).toBeInTheDocument();
});

test("the first message starts the conversation, which stays open in its space", async () => {
  const requests = stubApi(algo);
  const { router } = renderApp("/s/s-algo", { fresh: true });
  await screen.findByRole("region", { name: "지난 대화" });
  say("새 주제");
  say("하나 더"); // before the first one is saved
  await vi.waitFor(async () =>
    expect(await posts(requests)).toEqual([
      expect.objectContaining({ body: "새 주제", new_thread: true }),
      expect.objectContaining({ body: "하나 더", thread_id: "t2" }),
    ]),
  );
  await act(() => router.navigate("/approvals"));
  await act(() => router.navigate("/s/s-algo"));
  expect(await screen.findByText("새 주제")).toBeInTheDocument();

  fireEvent.click(await screen.findByRole("button", { name: "새 대화" }));
  expect(await screen.findByText(/아직 대화가 없어요/)).toBeInTheDocument();
});

test("a link to a message opens its conversation", async () => {
  stubApi(algo);
  const { router } = renderApp("/s/s-algo?m=t1", { fresh: true });
  expect(await screen.findByText("시험 계획 세우자")).toBeInTheDocument();
  expect(router.state.location.search).toBe("");
});

test("a link to a message that is gone keeps the conversation in use", async () => {
  stubApi(algo);
  renderApp("/s/s-algo?m=gone");
  expect(await screen.findByText("추가했어요")).toBeInTheDocument();
});
