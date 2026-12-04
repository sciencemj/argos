import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ApiError, type Message, type Task, type TodayCompanion } from "../api";
import { nextEventText, ribbonPercent } from "../todayCompanion";
import { Capped, sentDraft, splitDue, TodayPage } from "./TodayPage";

const L = (ko: string, en = ko) => ({ ko, en });

const COMPANION: TodayCompanion = {
  generated_at: "2026-12-04T00:40:00Z",
  briefing: {
    headline: L(
      "좋은 아침이에요. 오늘은 과제 3을 11:45에 시작해 두면 좋아요.",
      "Good morning.",
    ),
    body: L("오늘 일정은 2개예요.", "2 events today."),
  },
  ribbon: {
    start: 540,
    end: 1260,
    now: 580,
    blocks: [
      {
        kind: "event",
        start: 630,
        end: 705,
        title: "기계학습",
        channel_id: "os",
        event_id: "e1",
        suggestion_id: null,
      },
      {
        kind: "suggestion",
        start: 705,
        end: 780,
        title: "과제 3",
        channel_id: "os",
        event_id: null,
        suggestion_id: "focus-t1",
      },
    ],
  },
  autonomous_actions: [
    {
      id: "a1",
      text: L("재무 과제 4 마감을 12월 10일에서 12월 15일로 옮겼어요."),
      source: L("LMS · 08:10"),
      at: "2026-12-03T23:10:00Z",
      href: "/c/os/kanban?task=t9",
      undoable: true,
      undone: false,
    },
  ],
  suggestions: [
    {
      id: "focus-t1",
      kind: "focus",
      state: "pending",
      title: L("11:45~13:00에 과제 3을 시작할 시간을 잡아 둘까요?"),
      reason: L("내일 23:59 마감이에요."),
      result: L("캘린더에 넣었어요."),
      due_at: "2026-12-05T14:59:00Z",
      channel_id: "os",
      chips: [L("비는 75분")],
      slot_start: 705,
      slot_end: 780,
      options: [{ key: "accept", label: L("캘린더에 넣기") }],
      href: null,
      undoable: true,
      target_ids: ["t1"],
      token: "tok-focus",
      source: "rules",
    },
    {
      id: "approvals",
      kind: "approvals",
      state: "pending",
      title: L("승인을 기다리는 요청이 1개 있어요."),
      reason: L("확인을 받으려는 작업이에요."),
      result: null,
      due_at: null,
      channel_id: null,
      chips: [],
      slot_start: null,
      slot_end: null,
      options: [{ key: "open", label: L("승인 대기 보기") }],
      href: "/approvals",
      undoable: false,
      target_ids: [],
      token: "tok-approvals",
      source: "rules",
    },
  ],
  memories: [
    {
      id: "m1",
      text: "과제는 마감 전날 밤에 시작하는 편",
      created_at: "2026-12-01T00:00:00Z",
    },
  ],
};

const mocks = vi.hoisted(() => ({
  act: vi.fn(),
  undo: vi.fn(),
  forget: vi.fn(),
  post: vi.fn(),
  check: vi.fn(),
  thread: vi.fn(),
  composer: vi.fn(),
  dream: vi.fn(),
  extra: [] as TodayCompanion["suggestions"],
  sent: null as string | null, // what the stub composer sends; null: its draft
}));
const idle = (mutate: unknown) => ({ mutate, isPending: false, error: null });
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  useTodayCompanion: () => ({
    data: {
      ...COMPANION,
      suggestions: [...COMPANION.suggestions, ...mocks.extra],
    },
    isError: false,
    error: null,
  }),
  useToday: () => ({
    data: {
      events: [],
      due_tasks: [],
      inbox_count: 1,
      done_this_week: 0,
      done_last_week: 0,
    },
  }),
  useTasks: () => ({ data: [] }),
  useOpenInbox: () => ({
    data: {
      items: [
        {
          id: "i1",
          raw_text: "추천서 메일",
          created_at: "2026-12-01T00:00:00Z",
        },
      ],
    },
  }),
  useRoutines: () => ({
    data: {
      day: "2026-12-04",
      today: "2026-12-04",
      routines: [
        {
          id: "r1",
          title: "스트레칭",
          weekdays: "0123456",
          sort_order: 0,
          scheduled: true,
          done: false,
          streak: 4,
        },
      ],
    },
  }),
  useChannels: () => ({
    data: {
      areas: [],
      channels: [
        { id: "today", name: "today", kind: "system" },
        { id: "inbox", name: "inbox", kind: "system" },
        { id: "os", name: "운영체제", kind: "course" },
      ],
    },
  }),
  useActOnSuggestion: () => idle(mocks.act),
  useDreamNow: () => idle(mocks.dream),
  useUndoTodayAction: () => idle(mocks.undo),
  useForgetMemory: () => idle(mocks.forget),
  usePostMessage: () => idle(mocks.post),
  useCheckRoutine: () => idle(mocks.check),
  useUpdateTask: () => idle(vi.fn()),
  useThread: (id: string | null) => mocks.thread(id),
}));
// The chat rows and composer are feed.tsx's own (tested there); here only their wiring.
vi.mock("../feed", () => ({
  MessageItem: ({ message }: { message: Message }) => <p>{message.body}</p>,
  Composer: (props: {
    root?: Message;
    agentSession?: boolean;
    chatBar?: boolean;
    disabled?: boolean;
    draft?: { text: string; key: number };
    onPosted?: (m: Message) => void;
  }) => {
    mocks.composer(props);
    return (
      <button
        type="button"
        disabled={props.disabled}
        onClick={() =>
          props.onPosted?.({
            id: "m-new",
            body: mocks.sent ?? props.draft?.text ?? "",
          } as Message)
        }
      >
        보내기
      </button>
    );
  },
}));
const msg = (id: string, body: string) =>
  ({ id, body, channel_id: "today" }) as unknown as Message;
vi.mock("../mascot/MascotSlot", () => ({ MascotSlot: () => null }));

beforeEach(() => {
  localStorage.setItem("argos-language", "ko");
  localStorage.removeItem("argos-today-session");
  mocks.extra = [];
  mocks.sent = null;
  for (const m of [
    mocks.act,
    mocks.undo,
    mocks.forget,
    mocks.post,
    mocks.check,
    mocks.thread,
    mocks.composer,
    mocks.dream,
  ])
    m.mockReset();
  mocks.thread.mockReturnValue({ data: undefined, isError: false });
});
afterEach(cleanup);

const page = (url = "/today") =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <TodayPage />
    </MemoryRouter>,
  );
const task = (id: string, due: string) =>
  ({ id, due_at: due, status: "todo", channel_id: "c" }) as unknown as Task;

test("overdue deadlines are their own group, not 'within 3 days'", () => {
  const now = new Date("2026-12-04T03:00:00Z");
  const { upcoming, overdue } = splitDue(
    [
      task("old", "2026-09-21T14:59:00Z"),
      task("today", "2026-12-04T14:59:00Z"),
      task("soon", "2026-12-06T14:59:00Z"),
    ],
    now,
  );
  expect(upcoming.map((x) => x.id)).toEqual(["today", "soon"]);
  expect(overdue.map((x) => x.id)).toEqual(["old"]);
});

test("a long list shows five, the rest behind 'N개 더 보기'", () => {
  const items = Array.from({ length: 8 }, (_, i) => `item ${i}`);
  render(<Capped items={items} render={(x) => <p key={x}>{x}</p>} />);
  expect(screen.getAllByText(/^item/)).toHaveLength(5);
  fireEvent.click(screen.getByRole("button", { name: "3개 더 보기" }));
  expect(screen.getAllByText(/^item/)).toHaveLength(8);
  fireEvent.click(screen.getByRole("button", { name: "접기" }));
  expect(screen.getAllByText(/^item/)).toHaveLength(5);
});

test("five or fewer: no toggle", () => {
  render(<Capped items={["a", "b"]} render={(x) => <p key={x}>{x}</p>} />);
  expect(screen.queryByRole("button")).toBeNull();
});

test("ribbon positions and the line about what comes next", () => {
  const ribbon = COMPANION.ribbon;
  expect(ribbonPercent(ribbon, 540)).toBe(0);
  expect(ribbonPercent(ribbon, 900)).toBe(50);
  expect(ribbonPercent(ribbon, 2000)).toBe(100);
  expect(nextEventText(ribbon)).toBe("다음은 10:30 기계학습, 50분 남았어요");
  expect(nextEventText({ ...ribbon, now: 640 })).toBe(
    "지금 기계학습 중, 65분 남았어요",
  );
});

test("the briefing, four sections and the input are on one page", () => {
  page();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toContain(
    "과제 3을 11:45",
  );
  for (const name of ["먼저 해 둔 일", "같이 정할 일", "이렇게 본 이유"])
    expect(screen.getByRole("heading", { name })).toBeTruthy();
  expect(screen.getByRole("button", { name: "보내기" })).toBeTruthy();
});

test("the lead proposal has the one orange button; accept and dismiss reach the API", () => {
  page();
  const accept = screen.getByRole("button", { name: "캘린더에 넣기" });
  expect(accept.className).toContain("bg-cta");
  fireEvent.click(accept);
  expect(mocks.act).toHaveBeenCalledWith(
    expect.objectContaining({
      id: "focus-t1",
      action: "accept",
      token: "tok-focus",
      option: "accept",
      language: "ko",
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "오늘은 안 해요" }));
  expect(mocks.act).toHaveBeenLastCalledWith(
    expect.objectContaining({ id: "focus-t1", action: "dismiss" }),
  );
  // A link proposal opens its page and is an outline button.
  const approvals = screen.getByRole("link", { name: "승인 대기 보기" });
  expect(approvals.getAttribute("href")).toBe("/approvals");
  expect(approvals.className).not.toContain("bg-cta");
});

test("a dashed ribbon block jumps to its proposal", () => {
  page();
  const block = screen.getByRole("button", { name: "75분" });
  fireEvent.click(block);
  expect(document.activeElement?.textContent).toBe("캘린더에 넣기");
});

test("tiles open one list at a time; routines tick, inbox links", () => {
  page();
  const routine = screen.getByRole("button", { name: /^루틴/ });
  fireEvent.click(routine);
  expect(routine.getAttribute("aria-expanded")).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "스트레칭" }));
  expect(mocks.check).toHaveBeenCalledWith({
    id: "r1",
    day: "2026-12-04",
    done: true,
  });
  fireEvent.click(
    document.querySelector("[aria-controls=tile-inbox]") as HTMLElement,
  );
  expect(routine.getAttribute("aria-expanded")).toBe("false");
  expect(
    screen.getByRole("link", { name: "정리하기" }).getAttribute("href"),
  ).toBe("/c/inbox");
});

test("undo what Argos did, forget a memory", () => {
  page();
  fireEvent.click(screen.getByRole("button", { name: "되돌리기" }));
  expect(mocks.undo).toHaveBeenCalledWith("a1");
  fireEvent.click(screen.getByRole("button", { name: "잊어 줘" }));
  expect(mocks.forget).toHaveBeenCalledWith("m1");
});

test("the first message starts a #today conversation that is kept for reloads", () => {
  page();
  expect(mocks.composer).toHaveBeenLastCalledWith(
    expect.objectContaining({
      root: undefined,
      agentSession: true,
      chatBar: true,
    }),
  );
  expect(screen.queryByRole("heading", { name: "Argos와 대화" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(localStorage.getItem("argos-today-session")).toBe("m-new");
  expect(mocks.thread).toHaveBeenLastCalledWith("m-new");
});

test("an open conversation shows inline, replies go to its thread, 새 대화 clears it", () => {
  const root = msg("r1", "오후 일정 봐 줘");
  mocks.thread.mockImplementation((id: string | null) => ({
    data:
      id === "r1"
        ? { root, replies: [msg("a1", "11시에 시작해요")] }
        : undefined,
    isError: false,
  }));
  page("/today?session=r1");
  expect(screen.getByRole("heading", { name: "Argos와 대화" })).toBeTruthy();
  expect(screen.getByText("오후 일정 봐 줘")).toBeTruthy();
  expect(screen.getByText("11시에 시작해요")).toBeTruthy();
  expect(mocks.composer).toHaveBeenLastCalledWith(
    expect.objectContaining({ root }),
  );
  fireEvent.click(
    screen.getByRole("button", { name: "이번 주 마감만 보여 줘" }),
  );
  expect(mocks.post).toHaveBeenCalledWith(
    {
      channelId: "today",
      body: "이번 주 마감만 보여 줘",
      thread_root_id: "r1",
    },
    expect.anything(),
  );
  fireEvent.click(screen.getByRole("button", { name: "새 대화" }));
  expect(screen.queryByText("11시에 시작해요")).toBeNull();
  expect(mocks.thread).toHaveBeenLastCalledWith(null);
});

test("a quick chip with no conversation starts one; a gone conversation is dropped", () => {
  localStorage.setItem("argos-today-session", "gone");
  mocks.thread.mockImplementation((id: string | null) =>
    id === "gone"
      ? {
          data: undefined,
          isError: true,
          error: new ApiError(404, "not_found", "x"),
        }
      : { data: undefined, isError: false, error: null },
  );
  page();
  expect(localStorage.getItem("argos-today-session")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "인박스 메모 정리하자" }));
  expect(mocks.post).toHaveBeenCalledWith(
    { channelId: "today", body: "인박스 메모 정리하자", agent_session: true },
    expect.anything(),
  );
});

test("while the kept conversation loads, nothing can be sent as a new root", () => {
  localStorage.setItem("argos-today-session", "r1");
  mocks.thread.mockReturnValue({
    data: undefined,
    isError: false,
    error: null,
  });
  page();
  expect(
    (screen.getByRole("button", { name: "보내기" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  const chip = screen.getByRole("button", { name: "인박스 메모 정리하자" });
  expect((chip as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(chip);
  expect(mocks.post).not.toHaveBeenCalled();
  expect(localStorage.getItem("argos-today-session")).toBe("r1");
});

test("a transient error keeps the conversation and offers a retry", () => {
  localStorage.setItem("argos-today-session", "r1");
  const refetch = vi.fn();
  mocks.thread.mockReturnValue({
    data: undefined,
    isError: true,
    error: new ApiError(503, "unavailable", "잠시 후 다시"),
    refetch,
  });
  page();
  expect(localStorage.getItem("argos-today-session")).toBe("r1");
  expect(
    (screen.getByRole("button", { name: "보내기" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
  expect(refetch).toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "새 대화" }));
  expect(localStorage.getItem("argos-today-session")).toBeNull();
});

test("a ?session= link that loads as #today is remembered for the next visit", () => {
  localStorage.setItem("argos-today-session", "old");
  const root = msg("r2", "링크로 연 대화");
  mocks.thread.mockImplementation((id: string | null) => ({
    data: id === "r2" ? { root, replies: [] } : undefined,
    isError: false,
    error: null,
  }));
  page("/today?session=r2");
  expect(screen.getByText("링크로 연 대화")).toBeTruthy();
  expect(localStorage.getItem("argos-today-session")).toBe("r2");
});

test("a ?session= link still loading does not replace the kept conversation", () => {
  localStorage.setItem("argos-today-session", "old");
  mocks.thread.mockReturnValue({
    data: undefined,
    isError: false,
    error: null,
  });
  page("/today?session=r3");
  expect(localStorage.getItem("argos-today-session")).toBe("old");
});

test("a 404 ?session= link is dropped but the kept conversation stays", () => {
  localStorage.setItem("argos-today-session", "old");
  const root = msg("old", "기억해 둔 대화");
  mocks.thread.mockImplementation((id: string | null) =>
    id === "bad"
      ? {
          data: undefined,
          isError: true,
          error: new ApiError(404, "not_found", "x"),
        }
      : {
          data: id === "old" ? { root, replies: [] } : undefined,
          isError: false,
          error: null,
        },
  );
  page("/today?session=bad");
  expect(localStorage.getItem("argos-today-session")).toBe("old");
  expect(screen.getByText("기억해 둔 대화")).toBeTruthy();
  expect(mocks.thread).toHaveBeenLastCalledWith("old");
});

const DREAM: TodayCompanion["suggestions"][number] = {
  id: "dream-d1",
  kind: "dream",
  state: "pending",
  title: L("기계학습 중간고사 범위 정리하기"),
  reason: L("다음 주 화요일 시험인데 정리한 노트가 없어요."),
  result: null,
  due_at: null,
  channel_id: "os",
  chips: [L("준비", "Prep")],
  slot_start: null,
  slot_end: null,
  options: [{ key: "accept", label: L("정리 시작") }],
  href: null,
  undoable: false,
  target_ids: ["d1"],
  token: "tok-dream",
  source: "dream",
  prompt: "기계학습 중간고사 범위를 장별로 정리해 줘.",
};

test("a dreamed idea is badged; its prompt goes to the composer, not straight to chat", () => {
  mocks.extra = [DREAM];
  page();
  const card = document.getElementById("suggest-dream-d1");
  expect(card?.textContent).toContain("Argos 제안");
  expect(card?.textContent).toContain("다음 주 화요일 시험");
  fireEvent.click(screen.getByRole("button", { name: "정리 시작" }));
  // Nothing is sent or accepted yet: the user reads (and may edit) it first.
  expect(mocks.post).not.toHaveBeenCalled();
  expect(mocks.act).not.toHaveBeenCalled();
  expect(mocks.composer).toHaveBeenLastCalledWith(
    expect.objectContaining({
      draft: expect.objectContaining({ text: DREAM.prompt }),
    }),
  );
  // Sending it from the composer is what accepts the idea.
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(mocks.act).toHaveBeenCalledTimes(1);
  expect(mocks.act).toHaveBeenCalledWith(
    expect.objectContaining({
      id: "dream-d1",
      action: "accept",
      token: "tok-dream",
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(mocks.act).toHaveBeenCalledTimes(1); // only the message it was put in
});

test("a dreamed idea left unsent stays open", () => {
  mocks.extra = [DREAM];
  const view = page();
  fireEvent.click(screen.getByRole("button", { name: "정리 시작" }));
  view.unmount();
  page();
  expect(mocks.act).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "정리 시작" })).toBeTruthy();
});

test("새로 생각해보기 runs one dreaming pass", () => {
  page();
  fireEvent.click(screen.getByRole("button", { name: "새로 생각해보기" }));
  expect(mocks.dream).toHaveBeenCalled();
});

test("a replaced or cleared draft does not accept the dreamed idea", () => {
  mocks.extra = [DREAM];
  page();
  fireEvent.click(screen.getByRole("button", { name: "정리 시작" }));
  mocks.sent = "오늘 저녁 뭐 먹지"; // the user typed over the draft
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(mocks.act).not.toHaveBeenCalled();
  // The draft is gone with that send: a later message cannot accept it either.
  mocks.sent = DREAM.prompt ?? "";
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(mocks.act).not.toHaveBeenCalled();
});

test("sentDraft: spacing and added words are fine, a replaced prompt is not", () => {
  const prompt = "기계학습 중간고사 범위를\n장별로 정리해 줘.";
  expect(sentDraft("기계학습 중간고사 범위를 장별로 정리해 줘.", prompt)).toBe(
    true,
  );
  expect(
    sentDraft(
      "먼저 3장만. 기계학습 중간고사 범위를  장별로 정리해 줘.",
      prompt,
    ),
  ).toBe(true);
  expect(sentDraft("범위 정리해 줘", prompt)).toBe(false);
  expect(sentDraft("", prompt)).toBe(false);
  expect(sentDraft("아무거나", "  ")).toBe(false);
});
