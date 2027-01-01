import {
  act,
  cleanup,
  fireEvent,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import {
  chat,
  cloudProvider,
  doneRun,
  localProvider,
  pendingApproval,
  spaces,
} from "./fixtures";
import { handleMessage } from "./realtime";

import { english, renderApp, stubApi } from "./test-utils";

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
  // One quiet locality chip; who routed and which model sit in its tooltip.
  expect(await screen.findByText("이 기기에서 답함")).toHaveAttribute(
    "title",
    "Tev1 · Ollama · qwen3",
  );
  expect(screen.getByText("한 일: 할 일 추가")).toBeInTheDocument();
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

test("a sent message shows at once; a refused one gives the words back", async () => {
  let answer: (response: Response) => void = () => {};
  stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/runs": [],
    "POST /api/v1/spaces/s-algo/messages": () =>
      new Promise<Response>((resolve) => {
        answer = resolve;
      }),
  });
  renderApp("/s/s-algo");
  const box = await screen.findByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "내일 뭐 있어?" } });
  fireEvent.keyDown(box, { key: "Enter" });
  expect(box).toHaveValue("");
  const talk = screen.getByRole("region", { name: "대화" });
  expect(await within(talk).findByText("내일 뭐 있어?")).toHaveClass("sent-in");
  expect(within(talk).getByText("생각하는 중…")).toBeInTheDocument();

  answer(Response.json({ detail: "x", code: "no_provider" }, { status: 422 }));
  await vi.waitFor(() => expect(box).toHaveValue("내일 뭐 있어?"));
  expect(document.querySelector(".sent-in")).toBeNull();
  expect(screen.getByRole("alert")).toBeInTheDocument();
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
  expect(await screen.findByText("클라우드 · 대체")).toHaveClass("text-warn");
  expect(screen.getByText("승인을 기다리는 중…")).toBeInTheDocument();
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

test("an answer that repeats itself asks what to do, and is taken back", async () => {
  const run = {
    ...doneRun,
    id: "r9",
    message_id: "m1",
    status: "repeating" as const,
    steps: [],
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [chat[0]],
    "GET /api/v1/runs": [run],
    "POST /api/v1/runs/r9/repeating": () => new Response(null, { status: 204 }),
  });
  const { queryClient } = renderApp("/s/s-algo");
  const card = await screen.findByRole("region", {
    name: "답이 같은 말을 반복할 때",
  });
  const say = (type: "agent.token" | "agent.text", text: string) =>
    act(() => handleMessage(queryClient, { type, run_id: "r9", text }));
  say("agent.token", "좋아요 빙글빙글");
  expect(await screen.findByText("좋아요 빙글빙글")).toBeInTheDocument();
  say("agent.text", "좋아요");
  expect(await screen.findByText("좋아요")).toBeInTheDocument();
  const sent = () => requests.filter((r) => r.url.endsWith("/repeating"));
  for (const [i, [name, choice]] of [
    ["다시 쓰기", "anew"],
    ["계속하기", "on"],
    ["끝내기", "end"],
  ].entries()) {
    const button = within(card).getByRole("button", { name });
    await vi.waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    await vi.waitFor(() => expect(sent()).toHaveLength(i + 1));
    expect(await sent()[i]?.clone().json()).toEqual({ choice });
  }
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
  expect(await screen.findByText("내 네트워크에서 답함")).toBeInTheDocument();
  // The composer's chip (the space settings dialog has the same words, closed).
  expect(
    screen.getByRole("img", { name: "비공개 · 클라우드 안 씀" }),
  ).toBeInTheDocument();
  expect(screen.queryByText(/이 기기/)).not.toBeInTheDocument();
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

test("tool arguments read as key and value, not raw JSON; the approval note shows only while one waits", async () => {
  stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [doneRun],
  });
  renderApp("/s/s-algo");
  const steps = (await screen.findByText("한 일: 할 일 추가")).closest(
    "details",
  );
  expect(steps).not.toBeNull();
  expect(within(steps as HTMLElement).getByText("title")).toBeInTheDocument();
  expect(within(steps as HTMLElement).getByText("과제")).toBeInTheDocument();
  expect(steps).not.toHaveTextContent("{");
  expect(screen.queryByText(/승인을 기다리는 요청/)).toBeNull();
});

test("a pending approval shows the note under the composer", async () => {
  stubApi({
    ...base,
    "GET /api/v1/approvals": [pendingApproval],
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [doneRun],
  });
  renderApp("/s/s-algo");
  expect(
    await screen.findByText(/승인을 기다리는 요청 1개/),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "승인 대기에서 보기" }),
  ).toHaveAttribute("href", "/approvals");
});

test("replies render as Markdown without raw HTML; code blocks copy", async () => {
  const writeText = vi.fn(() => Promise.resolve());
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const body = [
    "## 정리",
    "",
    "- **굵게** 쓴 항목",
    "- `inline()` 코드",
    "",
    "```python",
    "print(1)",
    "```",
    "",
    "| 과목 | 마감 |",
    "| --- | --- |",
    "| 알고리즘 | 금요일 |",
    "",
    '<img src="x" onerror="alert(1)"><script>alert(2)</script>',
    "[나쁜 링크](javascript:alert(3)) [좋은 링크](https://example.com)",
  ].join("\n");
  stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [chat[0], { ...chat[1], body }],
    "GET /api/v1/runs": [doneRun],
  });
  renderApp("/s/s-algo");
  expect(
    await screen.findByRole("heading", { name: "정리" }),
  ).toBeInTheDocument();
  expect(screen.getByText("굵게").tagName).toBe("STRONG");
  expect(screen.getByText("inline()").tagName).toBe("CODE");
  expect(screen.getByRole("cell", { name: "알고리즘" })).toBeInTheDocument();
  expect(document.querySelector("main script, main img, [onerror]")).toBeNull();
  // An unsafe URL is dropped and the text stays plain.
  expect(screen.queryByRole("link", { name: "나쁜 링크" })).toBeNull();
  expect(screen.getByText("나쁜 링크")).toBeInTheDocument();
  // No real href: nothing (context menu included) can navigate from it.
  const good = screen.getByRole("link", { name: "좋은 링크" });
  expect(good).not.toHaveAttribute("href");
  expect(good).toHaveAttribute("title", expect.stringMatching(/^https:/));
  fireEvent.click(screen.getByRole("button", { name: "코드 복사" }));
  expect(writeText).toHaveBeenCalledWith("print(1)");
  expect(
    await screen.findByRole("button", { name: "복사했어요" }),
  ).toBeInTheDocument();
});

test("one click asks the same question again on the strong tier", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/providers": [cloudProvider, localProvider],
    "GET /api/v1/router": {
      adapter: "tev",
      tiers: { strong_cloud: { provider_id: "p-cloud", model_id: null } },
    },
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [doneRun],
    "POST /api/v1/spaces/s-algo/messages": { message: chat[0], run: doneRun },
  });
  renderApp("/s/s-algo");
  fireEvent.click(
    await screen.findByRole("button", { name: "더 강한 모델로 다시 답하기" }),
  );
  await vi.waitFor(async () => {
    const sent = requests.find((r) => r.method === "POST");
    expect(await sent?.clone().json()).toEqual({
      body: "과제 추가해줘",
      bot_id: null,
      provider_id: "p-cloud",
      model_id: null,
    });
  });
});

test("no escalation when the turn already ran there or must stay off the cloud", async () => {
  const strongRun = {
    ...doneRun,
    provider_id: "p-cloud",
    model_id: "claude-opus-5-5",
  };
  const routes = {
    ...base,
    "GET /api/v1/providers": [cloudProvider, localProvider],
    "GET /api/v1/router": {
      adapter: "tev",
      tiers: { strong_cloud: { provider_id: "p-cloud", model_id: null } },
    },
    "GET /api/v1/spaces/s-algo/messages": chat,
  };
  stubApi({ ...routes, "GET /api/v1/runs": [strongRun] });
  renderApp("/s/s-algo");
  await screen.findByText("추가했어요");
  expect(
    screen.queryByRole("button", { name: "더 강한 모델로 다시 답하기" }),
  ).toBeNull();
  cleanup();

  stubApi({
    ...routes,
    "GET /api/v1/spaces": spaces.map((s) =>
      s.id === "s-algo" ? { ...s, private: true } : s,
    ),
    "GET /api/v1/runs": [doneRun],
  });
  renderApp("/s/s-algo");
  await screen.findByText("추가했어요");
  expect(
    screen.queryByRole("button", { name: "더 강한 모델로 다시 답하기" }),
  ).toBeNull();
});

test("without a model connection the chat says so and links to settings", async () => {
  stubApi({
    ...base,
    "GET /api/v1/providers": [{ ...localProvider, enabled: false }],
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/runs": [],
  });
  renderApp("/s/s-algo");
  const note = await screen.findByRole("note");
  expect(note).toHaveTextContent("아직 연결된 모델이 없어요");
  expect(
    within(note).getByRole("link", { name: "모델 연결하기" }),
  ).toHaveAttribute("href", "/settings?tab=models");
});

test("attached or dropped files go to the space's knowledge with feedback", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/runs": [],
    "POST /api/v1/spaces/s-algo/files": (r: Request) =>
      Response.json(
        { id: new URL(r.url).searchParams.get("name") },
        { status: 201 },
      ),
  });
  renderApp("/s/s-algo");
  const input = await screen.findByTestId("composer-files");
  fireEvent.change(input, {
    target: { files: [new File(["# 노트"], "notes.md")] },
  });
  expect(
    await screen.findByText(/파일 1개를 자료에 올렸어요/),
  ).toBeInTheDocument();
  const box = screen.getByRole("textbox", { name: "메시지" });
  const form = box.closest("form") as HTMLFormElement;
  const files = [new File(["a"], "a.pdf"), new File(["b"], "b.txt")];
  fireEvent.dragOver(form, { dataTransfer: { types: ["Files"], files } });
  expect(
    screen.getByText(/여기에 놓으면 #알고리즘 자료로 올려요/),
  ).toBeInTheDocument();
  fireEvent.drop(form, { dataTransfer: { types: ["Files"], files } });
  expect(
    await screen.findByText(/파일 2개를 자료에 올렸어요/),
  ).toBeInTheDocument();
  const names = requests
    .filter((r) => r.method === "POST")
    .map((r) => new URL(r.url).searchParams.get("name"));
  expect(names).toEqual(["notes.md", "a.pdf", "b.txt"]);
  expect(await requests[requests.length - 1].clone().text()).toBe("b");
});

test("the thinking choice offers what the models take and says what was applied", async () => {
  const mlx = {
    ...localProvider,
    id: "p-mlx",
    kind: "mlx_local" as const,
    efforts: ["off" as const, "on" as const],
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/providers": [localProvider, mlx],
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [
      {
        ...doneRun,
        router_decision_json: {
          ...doneRun.router_decision_json,
          effort: "on",
        },
      },
    ],
    "POST /api/v1/spaces/s-algo/messages": { message: chat[0], run: doneRun },
  });
  renderApp("/s/s-algo");
  // Applied on the reply that took it.
  expect(
    await screen.findByText(/이 기기에서 답함 · 생각함/),
  ).toBeInTheDocument();
  // Auto routing: only what an enabled connection takes, and only where it is taken.
  fireEvent.click(await modelButton());
  fireEvent.click(await screen.findByRole("radio", { name: "생각함" }));
  expect(screen.queryByRole("radio", { name: "생각 높게" })).toBeNull();
  expect(screen.getByText(/지원하는 모델에만 적용/)).toBeInTheDocument();
  expect(await modelButton()).toHaveTextContent("모델 자동생각함");
  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "풀어서 생각해 줘" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await vi.waitFor(async () => {
    const sent = requests.find((r) => r.method === "POST");
    expect(await sent?.clone().json()).toEqual({
      body: "풀어서 생각해 줘",
      bot_id: null,
      effort: "on",
    });
  });
});

test("an answer says that its model did not take the step", async () => {
  const decision = { ...doneRun.router_decision_json, effort: null };
  stubApi({
    ...base,
    "GET /api/v1/providers": [localProvider],
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [
      {
        ...doneRun,
        router_decision_json: { ...decision, effort_refused: "high" },
      },
    ],
  });
  renderApp("/s/s-algo");
  const said = await screen.findByText(/생각 단계를 지원하지 않는 모델/);
  expect(said.title).toContain(
    '이 모델은 "생각 높게"를 지원하지 않아 단계 없이 답했어요',
  );
});

test("a bot with its own model offers only what that model takes", async () => {
  const codex = {
    ...localProvider,
    id: "p-codex",
    kind: "codex" as const,
    efforts: ["low" as const, "medium" as const, "high" as const],
  };
  const bot = {
    id: "b1",
    name: "thinker",
    display_name: "생각 도우미",
    avatar: null,
    system_prompt: "",
    provider_id: "p-mlx",
    model: "/models/qwen",
    permission_mode: null,
    created_at: doneRun.created_at,
    updated_at: doneRun.created_at,
    // From the server, for the bot's own model override (not the connection's default).
    efforts: ["off" as const, "on" as const],
  };
  stubApi({
    ...base,
    "GET /api/v1/providers": [codex],
    "GET /api/v1/bots": [bot],
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/runs": [],
  });
  renderApp("/s/s-algo");
  await screen.findByRole("textbox", { name: "메시지" });
  fireEvent.click(await modelButton());
  fireEvent.click(await screen.findByRole("radio", { name: "생각 도우미" }));
  fireEvent.click(await screen.findByRole("radio", { name: "생각함" }));
  expect(screen.queryByRole("radio", { name: "생각 높게" })).toBeNull();
  // A pinned model takes it for sure: no "받는 모델에만" hint.
  expect(screen.queryByText(/지원하는 모델에만 적용/)).toBeNull();
  // Who answers is seen without the panel, and is taken back there too.
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  expect(screen.getByText("답할 봇: 생각 도우미")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /봇 빼고/ }));
  expect(screen.queryByText(/답할 봇/)).toBeNull();
});

test("pictures go with the message only to a model that reads them, never silently dropped", async () => {
  const picture = new File(["png"], "a.png", { type: "image/png" });
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:a" }));
  const requests = stubApi({
    ...base,
    "GET /api/v1/providers": [localProvider],
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/runs": [],
  });
  renderApp("/s/s-algo");
  const box = await screen.findByRole("textbox", { name: "메시지" });
  expect(await canAttachPictures()).toBe(false);
  fireEvent.paste(box, { clipboardData: { files: [picture] } });
  expect(
    await screen.findByText(/지금 고른 모델은 사진을 볼 수 없어요/),
  ).toBeInTheDocument();
  expect(requests.some((r) => r.url.endsWith("/images"))).toBe(false);
});

test("a picture is uploaded, shown and sent with the message", async () => {
  const picture = new File(["png"], "a.png", { type: "image/png" });
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:a" }));
  const reader = {
    ...localProvider,
    id: "p-mlx",
    kind: "mlx_local" as const,
    images: true,
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/providers": [reader],
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/runs": [],
    "POST /api/v1/images": Response.json({ id: "img1" }, { status: 201 }),
    "POST /api/v1/spaces/s-algo/messages": { message: chat[0], run: doneRun },
  });
  renderApp("/s/s-algo");
  await vi.waitFor(async () => expect(await canAttachPictures()).toBe(true));
  fireEvent.change(screen.getByTestId("composer-pictures"), {
    target: { files: [picture] },
  });
  expect(
    await screen.findByRole("img", { name: "붙인 사진 1" }),
  ).toBeInTheDocument();
  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: "이거 뭐야?" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await vi.waitFor(async () => {
    const sent = requests.find(
      (r) => r.url.endsWith("/messages") && r.method === "POST",
    );
    expect(await sent?.clone().json()).toEqual({
      body: "이거 뭐야?",
      bot_id: null,
      images: ["img1"],
    });
  });
  expect(screen.queryByRole("img", { name: "붙인 사진 1" })).toBeNull();
});

const listOf = (...models: [string, "device" | "cloud"][]) => ({
  models: models.map(([id, locality]) => ({
    id,
    label: id,
    locality,
    efforts: [],
  })),
  complete: true,
  error: null,
});

const withModels = {
  ...base,
  "GET /api/v1/providers": [cloudProvider, localProvider],
  "GET /api/v1/providers/p-cloud/models": listOf(
    ["claude-opus-5-5", "cloud"],
    ["claude-haiku-5-5", "cloud"],
  ),
  "GET /api/v1/providers/p-local/models": listOf(
    ["qwen3", "device"],
    ["gemma4", "device"],
    ["gpt-oss:120b-cloud", "cloud"],
  ),
  "GET /api/v1/spaces/s-algo/messages": [],
  "GET /api/v1/runs": [],
};
const modelButton = () => screen.findByRole("button", { name: /^모델: / });
const canAttachPictures = async () => {
  fireEvent.click(await screen.findByRole("button", { name: "붙이기" }));
  await screen.findByRole("option", { name: /파일을 자료로 올리기/ });
  const found = screen.queryByRole("option", { name: /사진 붙이기/ });
  fireEvent.click(screen.getByRole("button", { name: "붙이기" }));
  return found !== null;
};

async function say(text: string) {
  const box = screen.getByRole("textbox", { name: "메시지" });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: "Enter" });
}

test("the composer picks any model of any connection and the space remembers it", async () => {
  localStorage.clear();
  const requests = stubApi({
    ...withModels,
    "POST /api/v1/spaces/s-algo/messages": { message: chat[0], run: doneRun },
  });
  renderApp("/s/s-algo");
  expect(await modelButton()).toHaveTextContent("모델 자동");
  fireEvent.click(await modelButton());
  expect(
    await screen.findByRole("option", { name: /claude-opus-5-5\s*기본 모델/ }),
  ).toBeInTheDocument();
  // The panel stays for the rest of the choices; another connection is one press away.
  fireEvent.click(screen.getByRole("button", { name: "Ollama" }));
  await screen.findByRole("option", { name: "gemma4" });
  expect(screen.queryByRole("option", { name: /claude/ })).toBeNull();
  const search = screen.getByRole("combobox", { name: "모델 검색" });
  fireEvent.change(search, { target: { value: "claude hai" } });
  expect(screen.getAllByRole("option")).toHaveLength(1);
  fireEvent.keyDown(search, { key: "Enter" });
  expect(await modelButton()).toHaveTextContent("claude-haiku-5-5");
  fireEvent.keyDown(search, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(await modelButton()).toHaveFocus();
  await say("안녕");
  await vi.waitFor(async () => {
    const sent = requests.find((r) => r.method === "POST");
    expect(await sent?.clone().json()).toEqual(
      expect.objectContaining({
        provider_id: "p-cloud",
        model_id: "claude-haiku-5-5",
      }),
    );
  });
  expect(JSON.parse(localStorage.getItem("argos.model.s-algo") ?? "")).toEqual({
    provider_id: "p-cloud",
    model_id: "claude-haiku-5-5",
  });
});

test.each([
  [
    "its connection is off",
    { ...cloudProvider, enabled: false },
    "claude-haiku-5-5",
    false,
  ],
  ["its connection lost the model", cloudProvider, "claude-old", false],
  ["the space became private", cloudProvider, "claude-haiku-5-5", true],
])(
  "a remembered model is not used once %s",
  async (_why, provider, id, isPrivate) => {
    localStorage.setItem(
      "argos.model.s-algo",
      JSON.stringify({ provider_id: "p-cloud", model_id: id }),
    );
    const requests = stubApi({
      ...withModels,
      "GET /api/v1/spaces": spaces.map((s) =>
        s.id === "s-algo" ? { ...s, private: isPrivate } : s,
      ),
      "GET /api/v1/providers": [provider, localProvider],
      "POST /api/v1/spaces/s-algo/messages": { message: chat[0], run: doneRun },
    });
    renderApp("/s/s-algo");
    await vi.waitFor(async () =>
      expect(await modelButton()).toHaveTextContent("모델 자동"),
    );
    await say("안녕");
    await vi.waitFor(async () => {
      const sent = requests.find((r) => r.method === "POST");
      expect(await sent?.clone().json()).toEqual({
        body: "안녕",
        bot_id: null,
      });
    });
    localStorage.clear();
  },
);

test("a private space offers no cloud model and does not ask the cloud", async () => {
  localStorage.clear();
  const requests = stubApi({
    ...withModels,
    "GET /api/v1/spaces": spaces.map((s) =>
      s.id === "s-algo" ? { ...s, private: true } : s,
    ),
  });
  renderApp("/s/s-algo");
  fireEvent.click(await modelButton());
  await screen.findByRole("option", { name: "gemma4" });
  expect(screen.queryByRole("option", { name: /claude|cloud/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Claude" }));
  expect(
    screen.getByText("비공개 스페이스에서는 쓸 수 없어요."),
  ).toBeInTheDocument();
  expect(requests.some((r) => r.url.includes("p-cloud/models"))).toBe(false);
});

test("the model menu marks the models that see", async () => {
  const listed = listOf(["qwen3", "device"], ["gemma4", "device"]);
  stubApi({
    ...withModels,
    "GET /api/v1/providers/p-local/models": {
      ...listed,
      models: listed.models.map((m) => ({ ...m, vision: m.id === "gemma4" })),
    },
  });
  renderApp("/s/s-algo");
  fireEvent.click(await modelButton());
  fireEvent.click(screen.getByRole("button", { name: "Ollama" }));
  const sees = await screen.findByRole("option", { name: /gemma4/ });
  expect(within(sees).getByText("비전")).toBeInTheDocument();
  expect(screen.getAllByText("비전")).toHaveLength(1);
});

test.each([
  ["gemma4", true],
  ["qwen3", false],
])(
  "a model picked in the composer takes pictures only if it reads them (%s)",
  async (id, reads) => {
    localStorage.setItem(
      "argos.model.s-algo",
      JSON.stringify({ provider_id: "p-local", model_id: id }),
    );
    const listed = listOf(["qwen3", "device"], ["gemma4", "device"]);
    stubApi({
      ...withModels,
      "GET /api/v1/providers/p-local/models": {
        ...listed,
        models: listed.models.map((m) => ({ ...m, images: m.id === "gemma4" })),
      },
    });
    renderApp("/s/s-algo");
    await vi.waitFor(async () =>
      expect(await modelButton()).toHaveTextContent(id),
    );
    expect(await canAttachPictures()).toBe(reads);
    localStorage.clear();
  },
);

test.each([
  ["cancelled", "중지함"],
  ["error", "답이 여기서 끊겼어요. 모델 연결을 확인해 주세요."],
] as const)(
  "an answer that ended early (%s) stays with a mark",
  async (status, mark) => {
    stubApi({
      ...base,
      "GET /api/v1/spaces/s-algo/messages": chat,
      "GET /api/v1/runs": [
        {
          ...doneRun,
          status,
          error_text: status === "error" ? "timeout" : null,
        },
      ],
    });
    renderApp("/s/s-algo");
    expect(await screen.findByText(mark)).toBeInTheDocument();
    expect(screen.getByText("한 일: 할 일 추가")).toBeInTheDocument();
    expect(screen.queryByText("중지했어요.")).toBeNull();
    expect(screen.queryByText(/답을 만들지 못했어요/)).toBeNull();
  },
);

test("a turn whose tool call stayed cut off says so, not a connection problem", async () => {
  stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [chat[0]],
    "GET /api/v1/runs": [
      {
        ...doneRun,
        status: "error",
        steps: [],
        error_text: "tool_call_cut: the model did not finish a tool call",
      },
    ],
  });
  renderApp("/s/s-algo");
  expect(
    await screen.findByText(/도구 호출을 끝까지 쓰지 못해 아무것도 실행하지/),
  ).toBeInTheDocument();
  expect(screen.queryByText(/모델 연결을 확인해 주세요/)).toBeNull();
});

test("an answer stopped for repeating itself says so under what it wrote", async () => {
  stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [
      {
        ...doneRun,
        status: "error",
        error_text: "answer_repeated: the model kept writing the same text",
      },
    ],
  });
  renderApp("/s/s-algo");
  expect(
    await screen.findByText("같은 말이 반복되어 멈췄어요."),
  ).toBeInTheDocument();
  expect(screen.queryByText(/모델 연결을 확인해 주세요/)).toBeNull();
});

const qwen4 = {
  key: "qwen4",
  label: "Qwen4-35B-A3B",
  repo: "org/qwen4",
  role: "chat",
  state: "ready",
  peak_memory: 8.8e9,
  extra_size: 0,
};

test.each([
  ["with the file", 0],
  ["without the file", 1.6e9],
])("Qwen4's turbo mode is set beside its model, %s", async (_, extra) => {
  localStorage.setItem(
    "argos.model.s-algo",
    JSON.stringify({ provider_id: "p-mlx", model_id: "org/qwen4" }),
  );
  let turbo = "on";
  const mlx = {
    ...localProvider,
    id: "p-mlx",
    name: "이 Mac",
    kind: "mlx_local" as const,
  };
  const requests = stubApi({
    ...withModels,
    "GET /api/v1/providers": [mlx, localProvider],
    "GET /api/v1/providers/p-mlx/models": listOf(["org/qwen4", "device"]),
    "GET /api/v1/mlx/models": {
      unavailable: null,
      models: [{ ...qwen4, extra_size: extra }],
    },
    "GET /api/v1/mlx/settings": () => ({ qwen4_turbo: turbo }),
    "PATCH /api/v1/mlx/settings": async (r: Request) => {
      turbo = (await r.clone().json()).qwen4_turbo;
      return { qwen4_turbo: turbo };
    },
  });
  renderApp("/s/s-algo");
  await vi.waitFor(async () =>
    expect(await modelButton()).toHaveTextContent("org/qwen4"),
  );
  // A sign beside the name, another one for the fastest.
  expect(
    await screen.findByRole("img", { name: "터보 모드 켜짐" }),
  ).toHaveAttribute("title", "터보 모드 켜짐");
  fireEvent.click(await modelButton());
  const fastest = await screen.findByRole("radio", { name: "최고 속도" });
  if (extra) {
    expect(fastest).toBeDisabled();
    expect(screen.getByText(/새 파일을 받으면/)).toBeInTheDocument();
  } else {
    fireEvent.click(fastest);
    await vi.waitFor(() => expect(fastest).toBeChecked());
    const sent = requests.find((r) => r.method === "PATCH");
    expect(await sent?.clone().json()).toEqual({ qwen4_turbo: "extreme" });
    expect(
      screen.getByRole("img", { name: "터보 모드: 최고 속도" }),
    ).toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole("radio", { name: "끄기" }));
  await vi.waitFor(() =>
    expect(screen.queryByRole("img", { name: /터보 모드/ })).toBeNull(),
  );
  fireEvent.click(screen.getByRole("radio", { name: "켜기" }));
  await screen.findByRole("img", { name: "터보 모드 켜짐" });
  // Another model has no such mode.
  fireEvent.click(screen.getByRole("button", { name: "Ollama" }));
  fireEvent.click(await screen.findByRole("option", { name: "gemma4" }));
  expect(screen.queryByRole("radio", { name: "최고 속도" })).toBeNull();
  expect(screen.queryByRole("img", { name: /터보 모드/ })).toBeNull();
  localStorage.clear();
});

test("a model's own steps are offered, and which one the default stands for", async () => {
  localStorage.setItem(
    "argos.model.s-algo",
    JSON.stringify({ provider_id: "p-mlx", model_id: "org/qwen4" }),
  );
  const steps = {
    efforts: [
      "off" as const,
      "low" as const,
      "high" as const,
      "xhigh" as const,
    ],
    effort_default: "high" as const,
  };
  const listed = listOf(["org/qwen4", "device"]);
  const routes = {
    ...withModels,
    "GET /api/v1/providers": [
      { ...localProvider, id: "p-mlx", kind: "mlx_local" as const },
    ],
    "GET /api/v1/providers/p-mlx/models": {
      ...listed,
      models: listed.models.map((m) => ({ ...m, ...steps })),
    },
    "GET /api/v1/mlx/models": { unavailable: null, models: [] },
  };
  stubApi(routes);
  renderApp("/s/s-algo");
  await vi.waitFor(async () =>
    expect(await modelButton()).toHaveTextContent("org/qwen4"),
  );
  fireEvent.click(await modelButton());
  const usual = await screen.findByRole("button", { name: "기본 · 높게" });
  expect(usual).toHaveAttribute("aria-pressed", "true");
  const line = within(screen.getByRole("radiogroup", { name: "생각" }));
  expect(
    line.getAllByRole("radio").map((r) => r.getAttribute("aria-label")),
  ).toEqual(["생각 안 함", "생각 낮게", "생각 높게", "생각 아주 높게"]);
  fireEvent.click(line.getByRole("radio", { name: "생각 아주 높게" }));
  expect(await modelButton()).toHaveTextContent("org/qwen4아주 높게");
  cleanup();

  const en = await english();
  en.stubApi(routes);
  en.renderApp("/s/s-algo");
  const button = await screen.findByRole("button", {
    name: "Model: org/qwen4",
  });
  fireEvent.click(button);
  await screen.findByRole("button", { name: "Default · High" });
  fireEvent.click(screen.getByRole("radio", { name: "Very high thinking" }));
  expect(button).toHaveTextContent("org/qwen4Very high");
  localStorage.clear();
});

test("the permission mode is chosen from a menu that says what each does", async () => {
  const requests = stubApi({
    ...withModels,
    "PATCH /api/v1/spaces/s-algo": spaces[2],
  });
  renderApp("/s/s-algo");
  fireEvent.click(
    await screen.findByRole("button", { name: "도구 실행 권한: 자동 편집" }),
  );
  fireEvent.click(await screen.findByRole("option", { name: /매번 묻기/ }));
  await vi.waitFor(async () => {
    const sent = requests.find((r) => r.method === "PATCH");
    expect(await sent?.clone().json()).toEqual({ permission_mode: "ask" });
  });
});

const fullAutoMenu = async () => {
  fireEvent.click(
    await screen.findByRole("button", { name: /^도구 실행 권한/ }),
  );
  return screen.findByRole("option", { name: /전부 자동/ });
};

test("전부 자동 is locked until the settings allow it, and says so to a keyboard too", async () => {
  const requests = stubApi({
    ...withModels,
    "GET /api/v1/settings/full-auto": { allowed: false },
  });
  renderApp("/s/s-algo");
  const locked = await fullAutoMenu();
  expect(locked).toHaveTextContent("지금은 잠겨 있어서");
  const list = screen.getByRole("listbox");
  fireEvent.keyDown(list, { key: "End" });
  expect(list).toHaveAttribute("aria-activedescendant", locked.id);
  fireEvent.keyDown(list, { key: "Enter" });
  expect(
    await screen.findByRole("checkbox", { name: /전부 자동/ }),
  ).not.toBeChecked();
  expect(requests.some((r) => r.method === "PATCH")).toBe(false);
});

test("전부 자동 is chosen once it is allowed, and a deletion is told by its name", async () => {
  const requests = stubApi({
    ...withModels,
    "GET /api/v1/settings/full-auto": { allowed: true },
    "PATCH /api/v1/spaces/s-algo": spaces[2],
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [
      {
        ...doneRun,
        steps: [
          {
            ...doneRun.steps?.[0],
            id: "d1",
            kind: "tool_call",
            tool_name: "delete_task",
            args_json: { id: "t-1" },
          },
          {
            ...doneRun.steps?.[0],
            id: "d2",
            kind: "tool_result",
            tool_name: "delete_task",
            result_json: { deleted: "t-1", title: "우유 사기" },
          },
        ],
      },
    ],
  });
  renderApp("/s/s-algo");
  expect(await screen.findByText("우유 사기")).toBeInTheDocument();
  await vi.waitFor(async () => {
    const option = await fullAutoMenu();
    expect(option).not.toHaveTextContent("잠겨");
    fireEvent.click(option);
  });
  await vi.waitFor(async () => {
    const sent = requests.find((r) => r.method === "PATCH");
    expect(await sent?.clone().json()).toEqual({
      permission_mode: "full_auto",
    });
  });
});

test("the circle says how much the last request took, and never guesses", async () => {
  const runs = [
    // Still before its first request: the one before it counts.
    { ...doneRun, id: "r2", message_id: "m3", status: "running" },
    { ...doneRun, context_used: 12_437, context_room: 32_000 },
  ];
  stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": runs,
  });
  renderApp("/s/s-algo");
  const amount = "약 12,400 / 32,000토큰 (39%)";
  const circle = await screen.findByRole("button", {
    name: `대화가 차지한 길이: ${amount}`,
  });
  fireEvent.focus(circle);
  expect(screen.getByRole("tooltip")).toHaveTextContent(amount);
  cleanup();

  stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [doneRun],
  });
  renderApp("/s/s-algo");
  await screen.findByRole("button", {
    name: "대화가 차지한 길이: 아직 몰라요",
  });
  expect(screen.queryByTestId("context-used")).toBeNull();
});

test("in English the composed lines read as English", async () => {
  const en = await english();
  const call = doneRun.steps?.[0];
  const steps = ["create_task", "list_events", "recall", "remember"].map(
    (tool_name, i) => ({ ...call, id: `c${i}`, tool_name }),
  );
  en.stubApi({
    ...base,
    "GET /api/v1/approvals": [
      { ...pendingApproval, id: "a1" },
      { ...pendingApproval, id: "a2" },
    ],
    "GET /api/v1/spaces/s-algo/messages": chat,
    "GET /api/v1/runs": [{ ...doneRun, steps }],
    "POST /api/v1/spaces/s-algo/files": {},
  });
  en.renderApp("/s/s-algo");
  expect(await screen.findByText("Answered · This device")).toBeInTheDocument();
  expect(
    screen.getByText("Steps: Add task, List events and 2 more"),
  ).toBeInTheDocument();
  expect(screen.getByText(/2 requests need approval ·/)).toBeInTheDocument();
  const upload = (...files: File[]) =>
    fireEvent.change(screen.getByTestId("composer-files"), {
      target: { files },
    });
  upload(new File(["a"], "a.md"));
  expect(
    await screen.findByText(/^Added 1 file to Files\. .* once it's indexed\.$/),
  ).toBeInTheDocument();
  upload(new File(["a"], "a.md"), new File(["b"], "b.md"));
  expect(
    await screen.findByText(
      /^Added 2 files to Files\. .* once they're indexed\.$/,
    ),
  ).toBeInTheDocument();
});
