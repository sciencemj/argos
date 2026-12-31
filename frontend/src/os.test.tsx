import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Bot, Dream, FollowUp, Memory, Today, WeeklyReview } from "./api";
import { setCommandBar } from "./commandBar";
import { pendingApproval, spaces } from "./fixtures";
import { headline } from "./pages/TodayPage";
import { lanes } from "./ribbon";
import { english, renderApp, stubApi } from "./test-utils";

const leave = () =>
  act(() => {
    window.dispatchEvent(new Event("pagehide"));
  });

afterEach(() => {
  leave(); // no toast (or the write it holds) crosses into the next test
  vi.unstubAllGlobals();
  setCommandBar(false);
});

const at = "2026-12-06T08:00:00+00:00";
const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/health": { status: "ok", version: "x" },
  "GET /api/v1/approvals": [],
  "GET /api/v1/bots": [],
  "GET /api/v1/providers": [],
  "GET /api/v1/messages": [],
  "GET /api/v1/spaces/s-today/messages": [],
  "GET /api/v1/spaces/s-algo/messages": [],
  "GET /api/v1/runs": [],
};

function memory(fields: Partial<Memory>): Memory {
  return {
    id: "m",
    scope: "main",
    content: "",
    created_at: at,
    origin: "explicit",
    status: "active",
    expires_at: null,
    source_message_id: null,
    source_space_id: null,
    superseded_by_id: null,
    source: null,
    ...fields,
  };
}

const dream: Dream = {
  id: "d1",
  title: "보고서 쪼개기",
  body: "마감이 지났어요",
  prompt: "보고서를 세 단계로 나눠 줘",
  status: "pending",
  expires_at: "2026-12-08T08:00:00+00:00",
  created_at: at,
};

const today: Today = {
  day: "2026-12-06",
  timezone: "Asia/Seoul",
  today_space_id: "s-today",
  events: [
    {
      id: "ev1",
      space_id: "s-algo",
      title: "알고리즘 수업",
      notes: null,
      location: null,
      starts_at: "2026-12-06T01:00:00+00:00",
      ends_at: "2026-12-06T02:15:00+00:00",
      start_date: null,
      end_date: null,
      rrule: "FREQ=WEEKLY;BYDAY=SA",
      exdates: null,
      created_at: at,
      updated_at: at,
    },
  ],
  due_tasks: [
    {
      id: "t1",
      space_id: "s-algo",
      title: "과제 3",
      notes: null,
      status: "todo",
      priority: null,
      due_at: "2026-12-01T09:00:00+00:00",
      position: 0,
      created_at: at,
      updated_at: at,
      waiting_on: "none",
      source_message_id: null,
      run_id: null,
      bot_id: null,
      artifact_step_id: null,
    },
  ],
  done_tasks: [],
  approvals: [pendingApproval],
  suggestions: [dream],
  memories: [memory({ id: "m1", content: "커피는 디카페인" })],
  pending_memories: [],
  follow_ups: [],
};

test("Today shows the briefing; accepting starts the #today turn on the server", async () => {
  let accepted = false;
  const requests = stubApi({
    ...base,
    "GET /api/v1/today": () => ({
      ...today,
      suggestions: accepted ? [] : [dream],
    }),
    "POST /api/v1/today/dream/d1/accept": () => {
      accepted = true;
      return {
        suggestion: { ...dream, status: "accepted" },
        space_id: "s-today",
        posted: {},
      };
    },
    "POST /api/v1/today/dream": {
      created: [],
      skipped: "no_local_provider",
    },
  });
  renderApp("/today");
  expect(await screen.findByText("알고리즘 수업")).toBeInTheDocument();
  // The headline sums the day up; what is done and remembered opens below.
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
    "지난 마감이 하나 있어요.",
  );
  expect(screen.getByText("커피는 디카페인")).not.toBeVisible();
  fireEvent.click(screen.getByText("기억 1"));
  expect(screen.getByText("커피는 디카페인")).toBeVisible();
  expect(screen.getByText("지남")).toBeInTheDocument();
  // One decision at a time: the approval, then the suggestion.
  const decide = screen.getByRole("region", { name: "같이 정할 일" });
  expect(within(decide).getByText("승인 대기")).toBeInTheDocument();
  expect(within(decide).getByText("1/2")).toBeInTheDocument();
  fireEvent.click(within(decide).getByRole("button", { name: "다음 정할 일" }));

  fireEvent.click(screen.getByRole("button", { name: "수락" }));
  await vi.waitFor(() =>
    expect(screen.queryByText("보고서 쪼개기")).toBeNull(),
  );
  // One request: the server sends the prompt, so a refused turn can't half-accept.
  expect(
    requests.filter((r) => r.method === "POST" && r.url.includes("/messages")),
  ).toEqual([]);

  fireEvent.click(screen.getByRole("button", { name: "지금 제안 만들기" }));
  expect(
    await screen.findByText(/이 Mac이나 내 네트워크의 모델이 없어/),
  ).toBeInTheDocument();
});

test("a refused accept keeps the suggestion and shows why", async () => {
  stubApi({
    ...base,
    "GET /api/v1/today": { ...today, approvals: [] },
    "POST /api/v1/today/dream/d1/accept": () =>
      Response.json(
        { detail: "no model connection is enabled", code: "no_provider" },
        { status: 422 },
      ),
  });
  renderApp("/today");
  fireEvent.click(await screen.findByRole("button", { name: "수락" }));
  const decide = screen.getByRole("region", { name: "같이 정할 일" });
  expect(
    await within(decide).findByText(/no model connection|모델/),
  ).toBeInTheDocument();
  expect(within(decide).getByText("보고서 쪼개기")).toBeInTheDocument();
  expect(within(decide).getByRole("button", { name: "수락" })).toBeEnabled();
});

test("⌘K opens the command bar: search hits jump, slash commands run", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/today": today,
    "GET /api/v1/tasks": [],
    "POST /api/v1/command": async (r: Request) => {
      const body = await r.clone().json();
      if (!body.run && body.text.startsWith("/"))
        return { kind: "preview", hits: [], action: "할 일 만들기 · 숙제" };
      if (!body.run)
        return {
          kind: "preview",
          hits: [{ kind: "space", id: "s-algo", title: "알고리즘" }],
        };
      return {
        kind: "created",
        created: {
          object_type: "task",
          id: "t9",
          title: "숙제",
          space_id: "s-algo",
        },
        space_id: "s-algo",
      };
    },
  });
  const { router } = renderApp("/today");
  await screen.findByText("알고리즘 수업");
  fireEvent.keyDown(window, { key: "k", metaKey: true });
  const box = await screen.findByRole("combobox", {
    name: "검색하거나 명령하기",
  });

  fireEvent.change(box, { target: { value: "알고" } });
  const list = screen.getByRole("listbox", { name: "결과" });
  expect(
    await within(list).findByRole("option", { name: /알고리즘/ }),
  ).toBeInTheDocument();
  fireEvent.keyDown(box, { key: "Enter" });
  await vi.waitFor(() =>
    expect(router.state.location.pathname).toBe("/s/s-algo"),
  );
  expect(screen.queryByRole("dialog", { name: "명령" })).toBeNull();

  fireEvent.keyDown(window, {
    key: " ",
    code: "Space",
    metaKey: true,
    shiftKey: true,
  });
  const again = await screen.findByRole("combobox");
  fireEvent.change(again, { target: { value: "/task 숙제 내일" } });
  expect(
    await screen.findByRole("option", { name: /할 일 만들기 · 숙제/ }),
  ).toBeInTheDocument();
  fireEvent.keyDown(again, { key: "Enter" });
  await vi.waitFor(() =>
    expect(router.state.location.search).toBe("?tab=tasks"),
  );
  const bodies = await Promise.all(
    requests
      .filter((r) => r.url.endsWith("/command"))
      .map((r) => r.clone().json()),
  );
  expect(bodies.filter((b) => b.run)).toEqual([
    { text: "/task 숙제 내일", space_id: "s-algo", run: true },
  ]);

  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  fireEvent.keyDown(await screen.findByRole("combobox"), { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "명령" })).toBeNull();
});

test("the space's tasks tab creates and completes tasks", async () => {
  const task = {
    ...today.due_tasks[0],
    title: "보고서",
    due_at: null,
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/tasks": [task],
    "POST /api/v1/tasks": () => Response.json(task, { status: 201 }),
    "PATCH /api/v1/tasks/t1": { ...task, status: "done" },
  });
  renderApp("/s/s-algo?tab=tasks");
  fireEvent.change(await screen.findByRole("textbox", { name: "새 할 일" }), {
    target: { value: "발표 준비" },
  });
  fireEvent.click(screen.getByRole("button", { name: "추가" }));
  await vi.waitFor(() =>
    expect(
      requests.some((r) => r.method === "POST" && r.url.endsWith("/tasks")),
    ).toBe(true),
  );
  const posted = requests.find(
    (r) => r.method === "POST" && r.url.endsWith("/tasks"),
  );
  expect(await posted?.clone().json()).toMatchObject({
    space_id: "s-algo",
    title: "발표 준비",
    due_at: null,
  });
  fireEvent.click(await screen.findByRole("checkbox", { name: "보고서 끝냄" }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "PATCH")).toBe(true),
  );
  const patched = requests.find((r) => r.method === "PATCH");
  expect(await patched?.clone().json()).toEqual({ status: "done" });
});

test("봇 + creates a bot that the chat can pick", async () => {
  const bot: Bot = {
    id: "b1",
    name: "paper",
    display_name: "논문 도우미",
    avatar: null,
    system_prompt: "",
    provider_id: null,
    model: null,
    permission_mode: null,
    created_at: at,
    updated_at: at,
  };
  let bots: Bot[] = [];
  const requests = stubApi({
    ...base,
    "GET /api/v1/today": today,
    "GET /api/v1/bots": () => bots,
    "POST /api/v1/bots": () => {
      bots = [bot];
      return Response.json(bot, { status: 201 });
    },
  });
  renderApp("/today");
  fireEvent.click(await screen.findByRole("button", { name: "봇 추가" }));
  const dialog = await screen.findByRole("dialog", { name: "봇 추가" });
  fireEvent.change(within(dialog).getByPlaceholderText("예: 논문 도우미"), {
    target: { value: "논문 도우미" },
  });
  fireEvent.change(within(dialog).getByPlaceholderText("paper-helper"), {
    target: { value: "paper" },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "추가하기" }));
  await vi.waitFor(() =>
    expect(
      requests.some((r) => r.method === "POST" && r.url.endsWith("/bots")),
    ).toBe(true),
  );
  const posted = requests.find(
    (r) => r.method === "POST" && r.url.endsWith("/bots"),
  );
  expect(await posted?.clone().json()).toMatchObject({
    name: "paper",
    display_name: "논문 도우미",
    provider_id: null,
    permission_mode: null,
  });
  const sidebar = screen.getByRole("navigation", { name: "사이드바" });
  expect(await within(sidebar).findByText("논문 도우미")).toBeInTheDocument();
});

test("the bot dialog keeps 전부 자동 locked and asks before it leaves for the setting", async () => {
  stubApi({
    ...base,
    "GET /api/v1/today": today,
    "GET /api/v1/settings/full-auto": { allowed: false },
  });
  renderApp("/today");
  fireEvent.click(await screen.findByRole("button", { name: "봇 추가" }));
  const dialog = await screen.findByRole("dialog", { name: "봇 추가" });
  fireEvent.change(within(dialog).getByPlaceholderText("예: 논문 도우미"), {
    target: { value: "논문 도우미" },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "권한" }));
  fireEvent.click(
    within(dialog).getByRole("option", { name: /전부 자동.*잠겨 있어서/ }),
  );
  expect(
    within(dialog).getByRole("button", { name: "권한" }),
  ).toHaveTextContent("스페이스 설정 따르기");
  const leave = await screen.findByRole("dialog", { name: "설정으로 갈까요?" });
  fireEvent.click(within(leave).getByRole("button", { name: "설정으로 가기" }));
  expect(
    await screen.findByRole("checkbox", { name: /전부 자동/ }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "봇 추가" })).toBeNull();
});

test("clearing a command removes its preview and keeps the input focused", async () => {
  stubApi({
    ...base,
    "POST /api/v1/command": {
      kind: "preview",
      hits: [],
      action: "할 일 만들기 · 숙제",
    },
  });
  renderApp("/quick");
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "/task 숙제" } });
  await screen.findByRole("option", { name: /할 일 만들기 · 숙제/ });
  const clear = screen.getByRole("button", { name: "입력 지우기" });
  clear.focus();
  fireEvent.click(clear);
  expect(input).toHaveFocus();
  expect(input).toHaveValue("");
  expect(screen.queryByRole("button", { name: "입력 지우기" })).toBeNull();
  expect(screen.queryByRole("option", { name: /숙제/ })).toBeNull();
});

test("Escape returns focus to a menu's button and allows reopening", async () => {
  stubApi(base);
  renderApp("/s/s-algo");
  const button = await screen.findByRole("button", { name: "붙이기" });
  fireEvent.click(button);
  const list = screen.getByRole("listbox", { name: "붙이기" });
  expect(list).toHaveFocus();
  fireEvent.keyDown(list, { key: "Escape" });
  expect(button).toHaveFocus();
  expect(screen.queryByRole("listbox")).toBeNull();
  fireEvent.click(button);
  expect(screen.getByRole("listbox", { name: "붙이기" })).toHaveFocus();
});

test("the command bar runs a command once while it is pending", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/today": today,
    "POST /api/v1/command": async (r: Request) => {
      const body = await r.clone().json();
      if (!body.run)
        return { kind: "preview", hits: [], action: "할 일 만들기 · 숙제" };
      return new Promise<never>(() => {}); // the server never answers
    },
  });
  renderApp("/today");
  await screen.findByText("알고리즘 수업");
  fireEvent.keyDown(window, { key: "k", metaKey: true });
  const box = await screen.findByRole("combobox");
  fireEvent.change(box, { target: { value: "/task 숙제" } });
  const option = await screen.findByRole("option", {
    name: /할 일 만들기 · 숙제/,
  });
  fireEvent.keyDown(box, { key: "Enter" });
  expect(await screen.findByText("처리 중…")).toBeInTheDocument();
  fireEvent.keyDown(box, { key: "Enter" });
  fireEvent.click(option);
  expect(box).toHaveAttribute("readonly");
  expect(screen.getByRole("button", { name: "입력 지우기" })).toBeDisabled();
  const runs = async () => {
    const posted = requests.filter(
      (r) => r.method === "POST" && r.url.endsWith("/command"),
    );
    const bodies = await Promise.all(posted.map((r) => r.clone().json()));
    return bodies.filter((b) => b.run).length;
  };
  await new Promise((r) => setTimeout(r, 50)); // let any second request go out
  expect(await runs()).toBe(1);
});

test("the tasks board shows columns and moves a card by drag or button", async () => {
  let saved = { ...today.due_tasks[0], title: "보고서" };
  let release: (ok: boolean) => void = () => {};
  const requests = stubApi({
    ...base,
    "GET /api/v1/tasks": () => [saved],
    "PATCH /api/v1/tasks/t1": async (r: Request) => {
      const patch = await r.clone().json();
      const ok = await new Promise<boolean>((resolve) => {
        release = resolve;
      });
      if (!ok) return new Response("{}", { status: 500 });
      saved = { ...saved, ...patch };
      return Response.json(saved);
    },
  });
  const column = (name: string) =>
    screen.getByRole("region", { name: `${name} 열` });
  renderApp("/s/s-algo?tab=tasks&view=board");
  expect(
    await within(
      await screen.findByRole("region", { name: "대기 열" }),
    ).findByText("보고서"),
  ).toBeInTheDocument();
  expect(within(column("대기")).getByRole("heading")).toHaveTextContent(
    "대기1",
  );
  expect(within(column("진행")).getByRole("heading")).toHaveTextContent(
    "진행0",
  );
  expect(within(column("대기")).getByText(/지남/)).toBeInTheDocument();

  fireEvent.drop(column("진행"), {
    dataTransfer: { types: ["text/x-argos-task"], getData: () => "t1" },
  });
  // Optimistic: the card moves before the server answers.
  expect(await within(column("진행")).findByText("보고서")).toBeInTheDocument();
  const patch = requests.find((r) => r.method === "PATCH");
  expect(await patch?.clone().json()).toEqual({ status: "in_progress" });
  release(true);
  await vi.waitFor(() => expect(saved.status).toBe("in_progress"));

  // A failed move shows the card in its new column, then puts it back.
  fireEvent.click(
    await within(column("진행")).findByRole("button", {
      name: "보고서 검토 열로 옮기기",
    }),
  );
  expect(await within(column("검토")).findByText("보고서")).toBeInTheDocument();
  release(false);
  expect(await within(column("진행")).findByText("보고서")).toBeInTheDocument();
  expect(within(column("검토")).queryByText("보고서")).toBeNull();
});

test("a board card renames inline and deletes", async () => {
  const task = { ...today.due_tasks[0], title: "보고서" };
  const requests = stubApi({
    ...base,
    "GET /api/v1/tasks": [task],
    "PATCH /api/v1/tasks/t1": { ...task, title: "최종 보고서" },
    "DELETE /api/v1/tasks/t1": new Response(null, { status: 204 }),
  });
  renderApp("/s/s-algo?tab=tasks&view=board");
  const todo = await screen.findByRole("region", { name: "대기 열" });
  fireEvent.click(await within(todo).findByText("보고서"));
  const input = within(todo).getByRole("textbox", { name: "할 일 제목" });
  fireEvent.change(input, { target: { value: "최종 보고서" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "PATCH")).toBe(true),
  );
  const patch = requests.find((r) => r.method === "PATCH");
  expect(await patch?.clone().json()).toEqual({ title: "최종 보고서" });

  fireEvent.click(within(todo).getByRole("button", { name: /지우기$/ }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "DELETE")).toBe(true),
  );
});

test("an inferred memory on Today waits for 확인 and shows where it came from", async () => {
  let status = "pending";
  const guess = memory({
    id: "m2",
    content: "아침형 인간",
    origin: "inferred",
    status: "pending",
    source_message_id: "msg1",
    source_space_id: "s-algo",
    source: {
      message_id: "msg1",
      space_id: "s-algo",
      space_name: "알고리즘",
      snippet: "나 보통 6시에 일어나",
    },
  });
  const sent: unknown[] = [];
  stubApi({
    ...base,
    "GET /api/v1/today": () => ({
      ...today,
      memories: status === "active" ? [{ ...guess, status }] : [],
      pending_memories: status === "pending" ? [guess] : [],
    }),
    "PATCH /api/v1/memories/m2": async (request: Request) => {
      const body = await request.json();
      sent.push(body);
      status = body.status;
      return { ...guess, status };
    },
  });
  renderApp("/today");
  await screen.findByText("확인할 기억 1");
  const waiting = screen.getByRole("region", { name: "확인 대기" });
  expect(within(waiting).getByText("아침형 인간")).toBeInTheDocument();
  fireEvent.click(
    within(waiting).getByRole("button", { name: /출처 · 알고리즘/ }),
  );
  expect(within(waiting).getByText("나 보통 6시에 일어나")).toBeInTheDocument();
  expect(
    within(waiting).getByRole("link", { name: "대화 열기" }),
  ).toHaveAttribute("href", "/s/s-algo?m=msg1");
  fireEvent.click(screen.getByRole("button", { name: "아침형 인간 확인" }));
  await vi.waitFor(() =>
    expect(screen.queryByRole("region", { name: "확인 대기" })).toBeNull(),
  );
  expect(sent).toEqual([{ status: "active" }]);
  expect(screen.getByText("아침형 인간")).toBeInTheDocument();
});

test("the space 기억 tab corrects, retracts and keeps retracted ones apart", async () => {
  const rows: Memory[] = [
    memory({ id: "a", content: "커피는 라떼", source_space_id: "s-algo" }),
    memory({
      id: "old",
      content: "옛 기억",
      superseded_by_id: "a",
    }),
    memory({ id: "r", content: "그만 쓴 기억", status: "retracted" }),
    memory({
      id: "e",
      content: "지난 학기 수업",
      expires_at: "2026-01-01T00:00:00+00:00",
    }),
  ];
  const sent: [string, unknown][] = [];
  const patch = (id: string) => async (request: Request) => {
    const body = await request.json();
    sent.push([id, body]);
    return rows.find((m) => m.id === id);
  };
  stubApi({
    ...base,
    "GET /api/v1/memories": (request: Request) =>
      new URL(request.url).searchParams.get("scope") === "main"
        ? [
            rows[0], // said here: listed once, above
            memory({ id: "g", content: "어디서나 기억", origin: "inferred" }),
          ]
        : rows,
    "PATCH /api/v1/memories/a": patch("a"),
  });
  renderApp("/s/s-algo?tab=memories");
  fireEvent.click(
    await screen.findByText("다른 곳에서 남긴, 어디서나 쓰는 기억 1"),
  );
  expect(
    screen.getByRole("button", { name: "어디서나 기억 고치기" }),
  ).toBeInTheDocument();
  expect(await screen.findByText("커피는 라떼")).toBeInTheDocument();
  expect(screen.queryByText("옛 기억")).toBeNull(); // replaced by a correction
  expect(screen.getAllByText("출처 미지정").length).toBeGreaterThan(0);
  expect(screen.getByText("그만 쓴 기억")).not.toBeVisible(); // folded away
  expect(screen.getByText("사용 중지·만료 2")).toBeInTheDocument();
  expect(screen.getByText(/^만료 · /)).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "커피는 라떼 고치기" }));
  const input = screen.getByRole("textbox", { name: "기억 고치기" });
  fireEvent.change(input, { target: { value: "커피는 디카페인" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await vi.waitFor(() =>
    expect(sent).toEqual([["a", { content: "커피는 디카페인" }]]),
  );

  fireEvent.click(
    screen.getByRole("button", { name: "커피는 라떼 사용 중지" }),
  );
  const dialog = await screen.findByRole("dialog", {
    name: "이 기억을 그만 쓸까요?",
  });
  expect(dialog).toHaveTextContent(
    "검색, 에이전트 대화, 오늘 요약과 제안에 쓰이지 않아요",
  );
  fireEvent.click(within(dialog).getByRole("button", { name: "사용 중지" }));
  await vi.waitFor(() =>
    expect(sent[1]).toEqual(["a", { status: "retracted" }]),
  );
});

test("asking before a memory is saved is a switch in the settings, off at first", async () => {
  const sent: unknown[] = [];
  stubApi({
    ...base,
    "GET /api/v1/memories/settings": () => ({ ask_first: sent.length > 0 }),
    "PUT /api/v1/memories/settings": async (request: Request) => {
      sent.push(await request.json());
      return sent[0];
    },
  });
  renderApp("/settings?tab=knowledge");
  const ask = await screen.findByRole("checkbox", {
    name: /저장하기 전에 묻기/,
  });
  expect(ask).not.toBeChecked();
  fireEvent.click(ask);
  await vi.waitFor(() => expect(ask).toBeChecked());
  expect(sent).toEqual([{ ask_first: true }]);
});

const decision: Today["approvals"][number] = {
  id: "dec1",
  action: "decision",
  payload_json: {
    question: "보고서 형식을 어떻게 할까요?",
    context: "교수님 공지에 형식 지정이 없어요.",
    options: ["A4 3쪽", "슬라이드 10장"],
    recommended: 0,
    task_id: "t1",
    space_id: "s-algo",
    actor: "agent:argos",
  },
  status: "pending",
  run_id: "r1",
  created_at: at,
  resolved_at: null,
  task_title: "과제 3",
};

test("a decision card shows the evidence and sends the picked option once", async () => {
  let open = true;
  const sent: unknown[] = [];
  stubApi({
    ...base,
    "GET /api/v1/today": () => ({
      ...today,
      approvals: open ? [decision] : [],
    }),
    "POST /api/v1/approvals/dec1/resolve": async (request: Request) => {
      sent.push(await request.json());
      open = false;
      return { ...decision, status: "approved" };
    },
  });
  renderApp("/today");
  const card = await screen.findByRole("region", {
    name: "결정 요청: 보고서 형식을 어떻게 할까요?",
  });
  expect(
    within(card).getByText("교수님 공지에 형식 지정이 없어요."),
  ).toBeInTheDocument();
  expect(
    within(card).getByRole("link", { name: "할 일 · 과제 3" }),
  ).toHaveAttribute("href", "/s/s-algo?tab=tasks");
  const recommended = within(card).getByRole("button", { name: /A4 3쪽/ });
  expect(recommended).toHaveTextContent("추천");
  expect(
    within(card).getByRole("button", { name: "슬라이드 10장" }),
  ).not.toHaveTextContent("추천");
  fireEvent.click(recommended);
  fireEvent.click(recommended); // a double click sends one answer
  await vi.waitFor(() =>
    expect(screen.queryByRole("region", { name: /결정 요청/ })).toBeNull(),
  );
  // Still time to think: 되돌리기 brings the card back and nothing was sent.
  fireEvent.click(screen.getByRole("button", { name: "되돌리기" }));
  fireEvent.click(await screen.findByRole("button", { name: /슬라이드 10장/ }));
  expect(sent).toEqual([]);
  leave(); // closing the page sends what was picked
  await vi.waitFor(() =>
    expect(sent).toEqual([{ approve: true, choice: "슬라이드 10장" }]),
  );
});

test("tasks show who acts next and link back to the conversation", async () => {
  const delegated = {
    ...today.due_tasks[0],
    title: "보고서 쓰기",
    waiting_on: "user" as const,
    artifact_step_id: "st1",
    source_message_id: "m1",
  };
  const working = {
    ...today.due_tasks[0],
    id: "t2",
    title: "자료 모으기",
    waiting_on: "bot" as const,
    source_message_id: "m1",
  };
  stubApi({ ...base, "GET /api/v1/tasks": [delegated, working] });
  renderApp("/s/s-algo?tab=tasks");
  const mine = (await screen.findByText("보고서 쓰기")).closest(
    "li",
  ) as HTMLElement;
  expect(within(mine).getByText("내 결정 대기")).toBeInTheDocument();
  expect(within(mine).getByRole("link", { name: "초안 보기" })).toHaveAttribute(
    "href",
    "/s/s-algo?m=m1",
  );
  const bot = screen.getByText("자료 모으기").closest("li") as HTMLElement;
  expect(within(bot).getByText("봇 작업 중")).toBeInTheDocument();
  expect(
    within(bot).getByRole("link", { name: "대화 보기" }),
  ).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "보드" }));
  const board = await screen.findByRole("region", { name: "대기 열" });
  expect(within(board).getByText("내 결정 대기")).toBeInTheDocument();
});

function followUp(fields: Partial<FollowUp>): FollowUp {
  return {
    id: "f1",
    space_id: "s-algo",
    prompt: "발표는 어땠어?",
    due_at: "2026-12-07T09:00:00+00:00",
    status: "asked",
    target_ref: null,
    asked_message_id: "m9",
    created_at: at,
    ...fields,
  };
}

test("an asked follow-up on Today is answered, snoozed or dismissed", async () => {
  let status: FollowUp["status"] = "asked";
  const sent: unknown[] = [];
  stubApi({
    ...base,
    "GET /api/v1/today": () => ({
      ...today,
      approvals: [],
      suggestions: [],
      follow_ups: status === "asked" ? [followUp({})] : [],
    }),
    "PATCH /api/v1/follow-ups/f1": async (request: Request) => {
      const body = await request.json();
      sent.push(body);
      status = body.status;
      return followUp({ status });
    },
  });
  renderApp("/today");
  const card = await screen.findByRole("region", {
    name: "후속 질문: 발표는 어땠어?",
  });
  expect(within(card).getByText("#알고리즘")).toBeInTheDocument();
  // The answer is typed in the composer, which says so and can be let go.
  fireEvent.click(within(card).getByRole("button", { name: "답하기" }));
  const input = screen.getByRole("textbox", { name: "메시지" });
  expect(input).toHaveFocus();
  expect(screen.getByText("답하는 중: 발표는 어땠어?")).toBeInTheDocument();
  fireEvent.keyDown(input, { key: "Escape" });
  expect(screen.queryByText(/답하는 중:/)).toBeNull();
  fireEvent.click(within(card).getByRole("button", { name: "답하기" }));
  fireEvent.change(input, { target: { value: "잘 끝났어" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await vi.waitFor(() =>
    expect(screen.queryByRole("region", { name: /후속 질문:/ })).toBeNull(),
  );
  expect(sent).toEqual([{ status: "answered", answer: "잘 끝났어" }]);
});

test("the weekly review shows the week, a local summary and promised follow-ups", async () => {
  const week: WeeklyReview = {
    since: "2026-11-29T08:00:00+00:00",
    until: "2026-12-06T08:00:00+00:00",
    done_tasks: [{ ...today.due_tasks[0], title: "과제 2", status: "done" }],
    decisions: [
      {
        ...pendingApproval,
        id: "d1",
        action: "decision",
        status: "approved",
        resolved_at: at,
        payload_json: { question: "보고서 형식은?", choice: "A4 3쪽" },
      },
    ],
    memories: [memory({ id: "m1", content: "커피는 디카페인" })],
    open_approvals: [],
    overdue_tasks: [today.due_tasks[0]],
    open_follow_ups: [followUp({})],
  };
  const created: unknown[] = [];
  const snoozed: unknown[] = [];
  stubApi({
    ...base,
    "GET /api/v1/review/weekly": week,
    "GET /api/v1/follow-ups": [
      followUp({ id: "f2", status: "scheduled", prompt: "과제는 냈어?" }),
    ],
    "POST /api/v1/review/weekly/summarize": {
      summary: null,
      skipped: "no_local_provider",
      model: null,
    },
    "POST /api/v1/follow-ups": async (request: Request) => {
      created.push(await request.json());
      return followUp({ id: "f3", status: "scheduled" });
    },
    "PATCH /api/v1/follow-ups/f2": async (request: Request) => {
      snoozed.push(await request.json());
      return followUp({ id: "f2", status: "snoozed" });
    },
  });
  renderApp("/review");
  const done = await screen.findByRole("region", { name: "완료한 일" });
  expect(within(done).getByText("과제 2")).toBeInTheDocument();
  const decisions = screen.getByRole("region", { name: "내린 결정" });
  expect(decisions).toHaveTextContent("보고서 형식은? → A4 3쪽");
  expect(
    screen.getByRole("region", { name: "새로 기억한 것" }),
  ).toHaveTextContent("커피는 디카페인");
  const open = screen.getByRole("region", { name: "아직 안 끝난 것" });
  expect(open).toHaveTextContent("마감 지남 과제 3");
  expect(open).toHaveTextContent("후속 질문 발표는 어땠어?");
  expect(screen.getByRole("link", { name: "주간 회고" })).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "로컬 모델로 요약" }));
  expect(
    await screen.findByText(
      /이 Mac이나 내 네트워크의 모델이 없어 요약하지 않았어요/,
    ),
  ).toBeInTheDocument();

  const promises = screen.getByRole("region", { name: "예약한 후속 질문" });
  fireEvent.change(
    within(promises).getByRole("textbox", { name: "후속 질문" }),
    {
      target: { value: "발표 준비는 어때?" },
    },
  );
  fireEvent.change(within(promises).getByLabelText("물어볼 날짜"), {
    target: { value: "2026-12-10" },
  });
  fireEvent.click(within(promises).getByRole("button", { name: "예약하기" }));
  await vi.waitFor(() => expect(created).toHaveLength(1));
  expect(created[0]).toMatchObject({
    space_id: "s-today",
    prompt: "발표 준비는 어때?",
  });

  const card = within(promises).getByRole("region", {
    name: "후속 질문: 과제는 냈어?",
  });
  expect(within(card).getByText("예정")).toBeInTheDocument();
  fireEvent.click(within(card).getByRole("button", { name: "내일로 미루기" }));
  await vi.waitFor(() => expect(snoozed).toEqual([{ status: "snoozed" }]));
});

test("a date typed with a task is read before saving, and can be left as words", async () => {
  const bodies: { text: string; run: boolean }[] = [];
  const requests = stubApi({
    ...base,
    "GET /api/v1/tasks": [],
    "POST /api/v1/command": async (r: Request) => {
      const body = await r.clone().json();
      bodies.push(body);
      return body.run
        ? {
            kind: "created",
            created: {
              object_type: "task",
              id: "t9",
              title: "보고서",
              space_id: "s-algo",
            },
          }
        : {
            kind: "preview",
            hits: [],
            action: "할 일 만들기 · 보고서 · 12월 24일 18:00 마감",
          };
    },
    "POST /api/v1/tasks": today.due_tasks[0],
  });
  renderApp("/s/s-algo?tab=tasks");
  const box = await screen.findByRole("textbox", { name: "새 할 일" });
  fireEvent.change(box, { target: { value: "보고서 내일 18:00까지" } });
  expect(await screen.findByText("12월 24일 18:00 마감")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "추가" }));
  await vi.waitFor(() =>
    expect(bodies.filter((b) => b.run)).toEqual([
      { text: "/task 보고서 내일 18:00까지", space_id: "s-algo", run: true },
    ]),
  );

  fireEvent.change(box, { target: { value: "영화 내일 보기" } });
  fireEvent.click(
    await screen.findByRole("button", { name: "날짜로 읽지 않기" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "추가" }));
  const posted = () =>
    requests.find((r) => r.method === "POST" && r.url.endsWith("/tasks"));
  await vi.waitFor(() => expect(posted()).toBeDefined());
  expect(await posted()?.clone().json()).toMatchObject({
    title: "영화 내일 보기",
    due_at: null,
  });
});

test("an event without a day opens the date fields instead of failing", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/events": [],
    "POST /api/v1/events": today.events[0],
  });
  renderApp("/s/s-algo?tab=events");
  fireEvent.change(await screen.findByRole("textbox", { name: "새 일정" }), {
    target: { value: "면담" },
  });
  fireEvent.click(screen.getByRole("button", { name: "추가" }));
  fireEvent.change(await screen.findByLabelText("일정 날짜"), {
    target: { value: "2026-12-24" },
  });
  fireEvent.click(screen.getByRole("button", { name: "추가" }));
  const posted = () => requests.find((r) => r.method === "POST");
  await vi.waitFor(() => expect(posted()).toBeDefined());
  expect(await posted()?.clone().json()).toMatchObject({
    title: "면담",
    start_date: "2026-12-24",
    end_date: "2026-12-25",
  });
});

test("a deleted task is gone at once and 되돌리기 reverts it through the log", async () => {
  let rows = [{ ...today.due_tasks[0], title: "보고서" }];
  const saved = rows;
  const requests = stubApi({
    ...base,
    "GET /api/v1/tasks": () => rows,
    "DELETE /api/v1/tasks/t1": () => {
      rows = [];
      return new Response(null, { status: 204 });
    },
    "GET /api/v1/events-log": [
      { id: "e8", object_id: "t1", kind: "object.updated", undone_at: null },
      { id: "e9", object_id: "t1", kind: "object.deleted", undone_at: null },
    ],
    "POST /api/v1/events-log/e9/undo": () => {
      rows = saved;
      return {};
    },
  });
  renderApp("/s/s-algo?tab=tasks");
  fireEvent.click(await screen.findByRole("button", { name: "보고서 지우기" }));
  await vi.waitFor(() =>
    expect(screen.queryByRole("checkbox", { name: "보고서 끝냄" })).toBeNull(),
  );
  expect(await screen.findByText("할 일을 지웠어요")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "되돌리기" }));
  expect(
    await screen.findByRole("checkbox", { name: "보고서 끝냄" }),
  ).toBeInTheDocument();
  expect(requests.some((r) => r.url.endsWith("/events-log/e9/undo"))).toBe(
    true,
  );
});

test("the headline says what is next, then what is due", () => {
  const now = new Date("2026-12-06T00:00:00Z");
  const [lecture] = today.events; // 01:00Z–02:15Z
  const due = { ...today.due_tasks[0], due_at: "2026-12-06T09:00:00Z" };
  expect(headline([lecture], [due], now)).toBe(
    "알고리즘 수업까지 1시간. 오늘 마감은 하나 남았어요.",
  );
  expect(headline([lecture], [], new Date("2026-12-06T02:00:00Z"))).toBe(
    "알고리즘 수업, 15분 뒤에 끝나요.",
  );
  expect(headline([lecture], [], new Date("2026-12-06T05:00:00Z"))).toBe(
    "오늘 일정은 다 끝났어요.",
  );
  expect(headline([], [], now)).toBe("오늘은 일정도 마감도 없어요.");
});

test("the headline in English, in every branch", async () => {
  await english();
  const { headline } = await import("./pages/TodayPage");
  const [event] = today.events; // 01:00Z–02:15Z
  const lecture = { ...event, title: "Algorithms lecture" };
  const now = new Date("2026-12-06T00:00:00Z");
  const during = new Date("2026-12-06T02:00:00Z");
  const after = new Date("2026-12-06T05:00:00Z");
  const due = (n: number, at = "2026-12-06T09:00:00Z") =>
    Array.from({ length: n }, () => ({ ...today.due_tasks[0], due_at: at }));
  const late = (n: number) => due(n, "2026-12-01T09:00:00Z");
  expect(headline([lecture], [], now)).toBe(
    "Algorithms lecture starts in 1 hr.",
  );
  expect(headline([lecture], [...due(1), ...late(1)], now)).toBe(
    "Algorithms lecture starts in 1 hr. You have one task due today.",
  );
  expect(headline([lecture], late(2), during)).toBe(
    "Algorithms lecture ends in 15 min. You have two overdue tasks.",
  );
  expect(headline([lecture], due(5), after)).toBe(
    "You have 5 tasks due today.",
  );
  expect(headline([], late(1), now)).toBe("You have one overdue task.");
  expect(headline([lecture], [], after)).toBe("No more events today.");
  expect(headline([], [], now)).toBe("Nothing scheduled or due today.");
});

test("Today in English: the date, the ribbon and what is counted below", async () => {
  const en = await english();
  en.stubApi({
    ...base,
    "GET /api/v1/today": {
      ...today,
      due_tasks: [],
      done_tasks: today.due_tasks,
      pending_memories: [
        memory({ id: "m2", status: "pending" }),
        memory({ id: "m3", status: "pending" }),
      ],
    },
  });
  en.renderApp("/today");
  expect(
    await screen.findByText(
      "1 completed task, 1 memory, 2 memories to confirm",
    ),
  ).toBeInTheDocument();
  expect(screen.getAllByText("Sunday, December 6")).not.toHaveLength(0);
  expect(
    screen.getByRole("region", { name: "Day timeline" }),
  ).toBeInTheDocument();
});

test("a ribbon label sits above every later one it would touch", () => {
  const spans: [number, number][] = [
    [0, 100],
    [50, 100],
    [120, 60],
    [300, 60],
  ];
  expect(lanes(spans)).toEqual([2, 1, 0, 0]);
});

test("in English a task's date is read from today and tomorrow", async () => {
  const en = await english();
  const requests = en.stubApi({
    ...base,
    "GET /api/v1/tasks": [],
    "POST /api/v1/command": {
      kind: "preview",
      hits: [],
      action: "New task · Report · Due Dec 24, 18:00",
    },
  });
  en.renderApp("/s/s-algo?tab=tasks");
  const box = await screen.findByRole("textbox", { name: "New task" });
  fireEvent.change(box, { target: { value: "Plan tomorrow's talk" } });
  await new Promise((r) => setTimeout(r, 250)); // longer than typing settles
  expect(requests.some((r) => r.method === "POST")).toBe(false);
  fireEvent.change(box, { target: { value: "Report Tomorrow 18:00" } });
  expect(await screen.findByText("Due Dec 24, 18:00")).toBeInTheDocument();
});
