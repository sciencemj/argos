import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Bot, Dream, Today } from "./api";
import { setCommandBar } from "./commandBar";
import { pendingApproval, spaces } from "./fixtures";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => {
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
    },
  ],
  done_tasks: [],
  approvals: [pendingApproval],
  suggestions: [dream],
  memories: [
    { id: "m1", scope: "main", content: "커피는 디카페인", created_at: at },
  ],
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
  // The briefing bar sums the day up; its lists open below it.
  expect(screen.getByRole("button", { name: /오늘 브리핑/ })).toHaveTextContent(
    "마감 1개 (지난 1개)",
  );
  expect(screen.getByText("커피는 디카페인")).not.toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /오늘 브리핑/ }));
  expect(screen.getByText("커피는 디카페인")).toBeVisible();
  expect(screen.getByText("지남")).toBeInTheDocument();
  expect(screen.getByText("커피는 디카페인")).toBeInTheDocument();
  const decide = screen.getByRole("region", { name: "같이 정할 일" });
  expect(within(decide).getByText("승인 대기")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "수락" }));
  await vi.waitFor(() =>
    expect(screen.queryByText("보고서 쪼개기")).toBeNull(),
  );
  // One request: the server sends the prompt, so a refused turn can't half-accept.
  expect(
    requests.filter((r) => r.method === "POST" && r.url.includes("/messages")),
  ).toEqual([]);

  fireEvent.click(screen.getByRole("button", { name: "지금 제안 생성" }));
  expect(
    await screen.findByText(/이 Mac이나 내 네트워크의 모델이 없어/),
  ).toBeInTheDocument();
});

test("a refused accept keeps the suggestion and shows why", async () => {
  stubApi({
    ...base,
    "GET /api/v1/today": today,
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
  const ran = requests.filter((r) => r.url.endsWith("/command"));
  expect(await ran[ran.length - 1].clone().json()).toMatchObject({
    text: "/task 숙제 내일",
    space_id: "s-algo",
    run: true,
  });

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
      name: "보고서 검토(으)로",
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
