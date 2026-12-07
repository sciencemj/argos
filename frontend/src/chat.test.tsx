import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { chat, doneRun, pendingApproval, spaces } from "./fixtures";
import { handleMessage } from "./realtime";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => vi.unstubAllGlobals());

const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/approvals": [],
  "GET /api/v1/tasks": [],
  "GET /api/v1/events": [],
};

test("shows replies with the router badge and tool steps, and sends a message", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [doneRun],
    "POST /api/v1/spaces/s-algo/messages": { message: chat[0], run: doneRun },
  });
  renderApp("/s/s-algo");
  expect(await screen.findByText("추가했어요")).toBeInTheDocument();
  expect(await screen.findByText("Tev1 → 이 기기")).toBeInTheDocument();
  expect(screen.getByText("도구 1번 사용")).toBeInTheDocument();
  expect(screen.getByText("할 일 추가")).toBeInTheDocument();

  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "내일 일정 알려줘" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await vi.waitFor(async () => {
    const sent = requests.find((r) => r.method === "POST");
    expect(await sent?.clone().json()).toEqual({
      body: "내일 일정 알려줘",
      bot_id: null,
    });
  });
});

test("streams a running reply and shows its approval inline", async () => {
  const running = {
    ...doneRun,
    id: "r2",
    message_id: "m1",
    status: "waiting_approval" as const,
    router_decision_json: {
      adapter: "rule",
      source: "fallback",
      locality: "cloud",
    },
    steps: [],
  };
  stubApi({
    ...base,
    "GET /api/v1/approvals": [pendingApproval],
    "GET /api/v1/spaces/s-algo/messages": [chat[0]],
    "GET /api/v1/runs": [running],
  });
  const { queryClient } = renderApp("/s/s-algo");
  expect(await screen.findByText("규칙 (대체) → 클라우드")).toHaveClass(
    "text-warn",
  );
  expect(screen.getByText("답을 쓰는 중…")).toBeInTheDocument();
  act(() => {
    handleMessage(queryClient, {
      type: "agent.token",
      run_id: "r2",
      text: "지우기 전에 ",
    });
    handleMessage(queryClient, {
      type: "agent.token",
      run_id: "r2",
      text: "확인할게요",
    });
  });
  expect(await screen.findByText("지우기 전에 확인할게요")).toBeInTheDocument();
  expect(
    screen.getByText("승인 대기", { selector: "span.text-danger" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "승인" })).toHaveClass(
    "bg-danger-bg",
  );
});

test("a refused turn explains itself in Korean", async () => {
  stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/runs": [],
    "POST /api/v1/spaces/s-algo/messages": () =>
      Response.json(
        { detail: "cloud budget exceeded", code: "budget_exceeded" },
        { status: 429 },
      ),
  });
  renderApp("/s/s-algo");
  const box = await screen.findByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "hi" } });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "클라우드 예산을 다 썼고",
  );
});

test("a private space on my network is not labelled as this Mac", async () => {
  const lanRun = {
    ...doneRun,
    router_decision_json: {
      ...doneRun.router_decision_json,
      locality: "lan",
      private: true,
    },
  };
  stubApi({
    ...base,
    "GET /api/v1/spaces": spaces.map((s) =>
      s.id === "s-algo" ? { ...s, private: true } : s,
    ),
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [lanRun],
  });
  renderApp("/s/s-algo");
  expect(await screen.findByText("Tev1 → 내 네트워크")).toBeInTheDocument();
  expect(screen.getByText("비공개 · 클라우드 안 씀")).toBeInTheDocument();
  expect(screen.queryByText("이 기기")).not.toBeInTheDocument();
});

test("while a reply is being written the composer's send turns into stop", async () => {
  const running = {
    ...doneRun,
    id: "r2",
    status: "running" as const,
    steps: [],
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [chat[0]],
    "GET /api/v1/runs": [running],
    "POST /api/v1/runs/r2/cancel": { ...running, status: "cancelled" },
  });
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "중지" });
  expect(screen.queryByRole("button", { name: "보내기" })).toBeNull();
  // Typing brings send back: a new message can be queued behind the reply.
  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "하나 더" } });
  expect(screen.getByRole("button", { name: "보내기" })).toBeEnabled();
  fireEvent.change(box, { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "중지" }));
  await vi.waitFor(() =>
    expect(
      requests.some(
        (r) => r.method === "POST" && r.url.endsWith("/runs/r2/cancel"),
      ),
    ).toBe(true),
  );
});
