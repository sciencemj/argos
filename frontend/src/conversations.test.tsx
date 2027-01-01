import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { conversation, setConversation } from "./conversation";
import { chat, doneRun, spaces } from "./fixtures";
import { pickOption } from "./test-select";
import { renderApp, stubApi, stubDesktop } from "./test-utils";

afterEach(() => {
  vi.useRealTimers();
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

// Six idle hours -------------------------------------------------------------------------

const HOUR = 3_600_000;
const START = new Date("2026-12-24T09:00:00Z").getTime();
const at = (hours: number) => new Date(START + hours * HOUR).toISOString();
/** Only the clock is fake: queries and timers run as usual. */
const clock = (hours: number) => vi.setSystemTime(START + hours * HOUR);

/** #algo with 시험 계획 on screen since 09:00, its last message then too. */
async function reading(handlers: Record<string, unknown> = {}) {
  vi.useFakeTimers({ toFake: ["Date"], now: START });
  const requests = stubApi({
    ...algo,
    "GET /api/v1/spaces/s-algo/threads": [{ ...threads[0], last_at: at(0) }],
    ...handlers,
  });
  setConversation("s-algo", "t1");
  const app = renderApp("/s/s-algo", { keep: true });
  await screen.findByText("시험 계획 세우자");
  return { ...app, requests };
}
/** Another app, then back to this window. */
const comeBack = () => {
  fireEvent.blur(window);
  fireEvent.focus(window);
};
const shown = () => screen.queryByText("시험 계획 세우자");
/** The check asked the server and had its chance to swap. */
const settled = async (requests: Request[], before: number) => {
  await vi.waitFor(() =>
    expect(
      requests.slice(before).filter((r) => /threads$|runs\?/.test(r.url)),
    ).toHaveLength(2),
  );
  await act(() => new Promise((done) => setTimeout(done, 20)));
};

test("coming back after six idle hours starts a new conversation", async () => {
  const { requests } = await reading();
  clock(5.9);
  comeBack();
  await act(() => new Promise((done) => setTimeout(done, 20)));
  expect(shown()).toBeInTheDocument();

  clock(6.1); // time alone never swaps the screen
  await act(() => new Promise((done) => setTimeout(done, 20)));
  expect(shown()).toBeInTheDocument();
  comeBack();
  const recent = await screen.findByRole("region", { name: "지난 대화" });
  expect(shown()).not.toBeInTheDocument();

  // Opened again from the list: that is use, so it stays.
  fireEvent.click(within(recent).getByRole("button", { name: /시험 계획/ }));
  expect(await screen.findByText("시험 계획 세우자")).toBeInTheDocument();
  comeBack();
  await act(() => new Promise((done) => setTimeout(done, 20)));
  expect(shown()).toBeInTheDocument();
  expect(requests.some((r) => r.method !== "GET")).toBe(false);
});

test("the check also runs when the window is shown and when the space opens", async () => {
  const { router } = await reading();
  clock(7);
  fireEvent(document, new Event("visibilitychange"));
  await screen.findByRole("region", { name: "지난 대화" });

  act(() => setConversation("s-algo", "t1"));
  await screen.findByText("시험 계획 세우자");
  await act(() => router.navigate("/approvals"));
  clock(14);
  await act(() => router.navigate("/s/s-algo"));
  await screen.findByRole("region", { name: "지난 대화" });
});

test("a message received meanwhile counts as use", async () => {
  const { requests } = await reading({
    "GET /api/v1/spaces/s-algo/threads": () => [
      { ...threads[0], last_at: at(Date.now() > START ? 4 : 0) },
    ],
  });
  clock(7);
  const before = requests.length;
  comeBack();
  await settled(requests, before);
  expect(shown()).toBeInTheDocument();
});

test.each(["running", "waiting_approval", "repeating"])(
  "a run that is %s keeps its conversation",
  async (status) => {
    const { requests } = await reading({
      "GET /api/v1/runs": [{ ...doneRun, status, message_id: "t1" }],
    });
    clock(7);
    const before = requests.length;
    comeBack();
    await settled(requests, before);
    expect(shown()).toBeInTheDocument();
  },
);

test("unsent text keeps the conversation until it is gone", async () => {
  await reading();
  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "쓰다 만 글" } });
  clock(7);
  comeBack();
  await act(() => new Promise((done) => setTimeout(done, 20)));
  expect(shown()).toBeInTheDocument();
  expect(box).toHaveValue("쓰다 만 글");
  fireEvent.change(box, { target: { value: "" } });
  comeBack();
  await screen.findByRole("region", { name: "지난 대화" });
});

test("a link opens an idle conversation and leaves it open", async () => {
  const { router } = await reading();
  await act(() => router.navigate("/approvals"));
  clock(7);
  await act(() => router.navigate("/s/s-algo?m=t1"));
  await screen.findByText("시험 계획 세우자");
  comeBack();
  await act(() => new Promise((done) => setTimeout(done, 20)));
  expect(shown()).toBeInTheDocument();
});

test("coming back from an artifact's frame is not coming back to the app", async () => {
  await reading();
  clock(7);
  const frame = document.body.appendChild(document.createElement("iframe"));
  frame.focus();
  comeBack();
  await act(() => new Promise((done) => setTimeout(done, 20)));
  frame.remove();
  expect(shown()).toBeInTheDocument();
});

test("새 대화 keeps the unsent text and puts the focus in the composer", async () => {
  const requests = stubApi(algo);
  renderApp("/s/s-algo?m=t1", { fresh: true });
  await screen.findByText("시험 계획 세우자");
  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "새 주제" } });

  fireEvent.click(screen.getByRole("button", { name: "새 대화" }));
  expect(await screen.findByText(/아직 대화가 없어요/)).toBeInTheDocument();
  expect(box).toHaveFocus();
  expect(box).toHaveValue("새 주제");
  // Already in a new conversation: only the menu is left.
  expect(
    screen.queryByRole("button", { name: "새 대화" }),
  ).not.toBeInTheDocument();
  fireEvent.keyDown(box, { key: "Enter" });
  await vi.waitFor(async () =>
    expect(await posts(requests)).toEqual([
      expect.objectContaining({ body: "새 주제", new_thread: true }),
    ]),
  );
});

const quietDay = {
  day: "2026-12-06",
  timezone: "Asia/Seoul",
  today_space_id: "s-today",
  events: [],
  due_tasks: [],
  approvals: [],
};

test("⌘N starts a new conversation in the space on screen, elsewhere in Today", async () => {
  const requests = stubApi({ ...algo, "GET /api/v1/today": quietDay });
  const { tell } = stubDesktop();
  const { router } = renderApp("/s/s-algo?m=t1", { fresh: true });
  await screen.findByText("시험 계획 세우자");
  const box = () => screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box(), { target: { value: "새 주제" } });
  tell("argos:command", "new-chat");
  expect(conversation("s-algo")).toBe("new");
  expect(box()).toHaveFocus();
  expect(box()).toHaveValue("새 주제");

  // From another tab of the space: its chat opens first.
  await act(() => router.navigate("/s/s-algo?tab=tasks"));
  act(() => setConversation("s-algo", "t1"));
  tell("argos:command", "new-chat");
  expect(router.state.location.search).toBe("");
  await vi.waitFor(() => expect(box()).toHaveFocus());
  expect(conversation("s-algo")).toBe("new");

  await act(() => router.navigate("/approvals"));
  act(() => setConversation("s-today", "default"));
  tell("argos:command", "new-chat");
  expect(router.state.location.pathname).toBe("/today");
  await vi.waitFor(() => expect(box()).toHaveFocus());
  expect(conversation("s-today")).toBe("new");
  // Only the page changed: no answer was stopped, nothing was sent.
  expect(requests.every((r) => r.method === "GET")).toBe(true);
});

test("the message box is outside what scrolls, and the wheel over it still scrolls", async () => {
  stubApi(algo);
  renderApp("/s/s-algo", { fresh: true });
  const box = await screen.findByRole("textbox", { name: "메시지" });
  const scroller = document.querySelector("[data-scroller]") as HTMLElement;
  expect(scroller).not.toContainElement(box);
  const scrollBy = vi.fn();
  scroller.scrollBy = scrollBy;
  fireEvent.wheel(box, { deltaY: 40 });
  expect(scrollBy).toHaveBeenCalledWith(0, 40);

  // A long text scrolls itself.
  box.style.overflowY = "auto";
  Object.defineProperty(box, "scrollHeight", { value: 400 });
  fireEvent.wheel(box, { deltaY: 40 });
  expect(scrollBy).toHaveBeenCalledTimes(1);
});
