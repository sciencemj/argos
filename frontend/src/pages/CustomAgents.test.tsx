import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeAll, beforeEach, expect, test, vi } from "vitest";
import type { Agent } from "../api";
import { BotSection } from "../layout/Sidebar";
import { selectValue } from "../test-select";
import { BotDialog } from "./CustomAgents";

const mocks = vi.hoisted(() => ({
  save: { mutate: vi.fn(), isPending: false, error: null as unknown },
  modelsFor: vi.fn(),
  agents: [] as Record<string, unknown>[],
  remove: vi.fn(),
  openDM: vi.fn(),
  tools: [] as Record<string, unknown>[],
}));
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  useOpenDM: () => ({ mutate: mocks.openDM }),
  useUnread: () => ({ data: {} }),
  agentExportUrl: (name: string) => `/export/${name}`,
  useAgents: () => ({ data: mocks.agents }),
  useAgentTools: () => ({ data: mocks.tools }),
  useChannels: () => ({ data: { channels: [] } }),
  useDeleteAgent: () => ({
    mutate: mocks.remove,
    isPending: false,
    error: null,
  }),
  useImportAgent: () => ({ mutate: vi.fn(), isPending: false, error: null }),
  useSaveAgent: () => mocks.save,
  useProviders: () => ({
    data: [
      {
        id: "home",
        name: "Home",
        kind: "ollama",
        base_url: "http://127.0.0.1:11434/v1",
        has_api_key: false,
        strict_locality: null,
        locality: "device",
        is_default: true,
      },
      {
        id: "gpu",
        name: "GPU",
        kind: "ollama",
        base_url: "http://192.0.2.10:11434/v1",
        has_api_key: false,
        strict_locality: null,
        locality: "network",
        is_default: false,
      },
      {
        id: "lm",
        name: "LM",
        kind: "openai",
        base_url: "http://192.0.2.11:1234/v1",
        has_api_key: false,
        strict_locality: null,
        locality: "network",
        is_default: false,
      },
    ],
  }),
  useAgentModels: (backend: string, providerId?: string | null) => {
    mocks.modelsFor(backend, providerId);
    return {
      data: {
        models: [
          {
            id: "gemma4:e4b",
            label: "gemma4:e4b",
            description: "",
            default: false,
          },
        ],
      },
    };
  },
}));

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function showModal() {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function close() {
    this.open = false;
  };
});
beforeEach(() => {
  localStorage.setItem("argos-language", "ko");
  mocks.save.mutate.mockReset();
  mocks.modelsFor.mockReset();
  mocks.agents = [];
  mocks.openDM.mockReset();
  mocks.tools = [];
  mocks.remove.mockReset();
});
afterEach(cleanup);

function openNewAgent(connection: string) {
  render(<BotDialog agent={null} onClose={() => {}} />);
  fireEvent.change(screen.getByLabelText("@이름"), {
    target: { value: "gemma" },
  });
  fireEvent.change(screen.getByLabelText("표시 이름"), {
    target: { value: "Gemma" },
  });
  selectValue(screen.getByLabelText("모델 연결"), connection);
}

test("picks provider then model", () => {
  openNewAgent("gpu");
  expect(mocks.modelsFor).toHaveBeenLastCalledWith("native", "gpu");
  selectValue(screen.getByLabelText("모델"), "gemma4:e4b");
  fireEvent.click(screen.getByRole("button", { name: "만들기" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({
      backend: "native", // a model connection: Argos's own tool loop
      provider_id: "gpu",
      model: "gemma4:e4b",
      send_images: false,
    }),
    expect.anything(),
  );
});

test("send images toggle only for openai providers", () => {
  openNewAgent("gpu");
  expect(screen.queryByLabelText("이미지 보내기")).toBeNull();
  selectValue(screen.getByLabelText("모델 연결"), "lm");
  fireEvent.click(screen.getByLabelText("이미지 보내기"));
  fireEvent.click(screen.getByRole("button", { name: "만들기" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({ provider_id: "lm", send_images: true }),
    expect.anything(),
  );
});

test("changing provider clears model", () => {
  openNewAgent("gpu");
  selectValue(screen.getByLabelText("모델"), "gemma4:e4b");
  selectValue(screen.getByLabelText("모델 연결"), "home");
  expect(screen.getByLabelText("모델").dataset.value).toBe("");
});

test("default provider is sent as null", () => {
  openNewAgent("home");
  fireEvent.click(screen.getByRole("button", { name: "만들기" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({ provider_id: null }),
    expect.anything(),
  );
});

const BOT: Agent = {
  id: "a1",
  name: "gemma",
  display_name: "Gemma",
  avatar: null,
  backend: "ollama",
  model: "gemma4:e4b",
  is_builtin: false,
  system_prompt: null,
  tools: [],
  channel_ids: [] as string[],
  available: true,
  problem: null,
  provider_id: "gpu",
  send_images: false,
  private_ok: false,
};

test("Claude Code and Codex are connections in the same list", () => {
  openNewAgent("codex");
  expect(mocks.modelsFor).toHaveBeenLastCalledWith("codex", undefined);
  fireEvent.click(screen.getByRole("button", { name: "만들기" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({ backend: "codex", provider_id: null }),
    expect.anything(),
  );
});

test("renames an existing bot; an older ollama bot keeps its backend", () => {
  render(<BotDialog agent={BOT} onClose={() => {}} />);
  const handle = screen.getByLabelText("@이름") as HTMLInputElement;
  fireEvent.change(handle, { target: { value: "Gem2" } });
  fireEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({
      editing: "gemma",
      name: "gem2",
      backend: "ollama",
      provider_id: "gpu",
    }),
    expect.anything(),
  );
});

test("a Claude Code bot opens on Claude Code; unchanged handle not sent", () => {
  const claude: Agent = { ...BOT, backend: "claude_code", provider_id: null };
  render(<BotDialog agent={claude} onClose={() => {}} />);
  expect(screen.getByLabelText("모델 연결").textContent).toContain(
    "Claude Code",
  );
  fireEvent.click(screen.getByRole("button", { name: "저장" }));
  const [body] = mocks.save.mutate.mock.calls[0];
  expect(body).toMatchObject({ backend: "claude_code", name: undefined });
  expect(body).not.toHaveProperty("channel_ids"); // the channels' own picks stay
});

test("sidebar 봇: only the user's bots, + opens the form", () => {
  mocks.agents = [
    {
      ...BOT,
      id: "b1",
      name: "claude",
      display_name: "Claude",
      is_builtin: true,
    },
    BOT,
  ];
  render(
    <MemoryRouter>
      <BotSection />
    </MemoryRouter>,
  );
  expect(screen.getByText("봇")).toBeTruthy();
  expect(screen.queryByText("Claude")).toBeNull(); // built-in agents are not listed
  expect(screen.queryByText("/ask 기본값")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Gemma" }));
  expect(mocks.openDM).toHaveBeenCalledWith("gemma", expect.anything());
  fireEvent.click(screen.getByRole("button", { name: "봇 만들기" }));
  expect(screen.getByRole("dialog")).toBeTruthy();
  expect(screen.getByRole("button", { name: "YAML 가져오기" })).toBeTruthy();
});

test("right-click a bot to edit it, or delete after a confirmation", () => {
  mocks.agents = [BOT];
  render(
    <MemoryRouter>
      <BotSection />
    </MemoryRouter>,
  );
  fireEvent.contextMenu(screen.getByRole("button", { name: "Gemma" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "수정" }));
  expect(screen.getByText("@gemma 수정")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "취소" }));
  fireEvent.contextMenu(screen.getByRole("button", { name: "Gemma" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "봇 삭제…" }));
  expect(mocks.remove).not.toHaveBeenCalled();
  const dialog = screen.getByRole("dialog");
  fireEvent.click(
    [...dialog.querySelectorAll("button")].find(
      (b) => b.textContent === "삭제",
    ) as HTMLButtonElement,
  );
  expect(mocks.remove).toHaveBeenCalledWith("gemma");
});

test("a Hermes bot stays on Hermes when edited", () => {
  const hermes: Agent = { ...BOT, backend: "hermes", provider_id: null };
  render(<BotDialog agent={hermes} onClose={() => {}} />);
  expect(screen.getByLabelText("모델 연결").textContent).toContain("Hermes");
  fireEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({ backend: "hermes", provider_id: null }),
    expect.anything(),
  );
});

test("Hermes is offered only to a bot already on it", () => {
  openNewAgent("home");
  fireEvent.click(screen.getByLabelText("모델 연결"));
  expect(screen.queryByRole("option", { name: "Hermes" })).toBeNull();
});

test("each bot row has an actions button for keyboard and touch", () => {
  mocks.agents = [BOT];
  render(
    <MemoryRouter>
      <BotSection />
    </MemoryRouter>,
  );
  const actions = screen.getByRole("button", { name: "Gemma 메뉴" });
  actions.focus();
  expect(document.activeElement).toBe(actions); // tabbable
  fireEvent.click(actions);
  expect(mocks.openDM).not.toHaveBeenCalled(); // not the row's own click
  fireEvent.click(screen.getByRole("menuitem", { name: "수정" }));
  expect(screen.getByText("@gemma 수정")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "취소" }));
  fireEvent.click(actions);
  expect(screen.getByRole("menuitem", { name: "내보내기" })).toBeTruthy();
  expect(screen.getByRole("menuitem", { name: "봇 삭제…" })).toBeTruthy();
});

const tool = (name: string, kind: string) => ({
  name,
  kind,
  description: "",
  source: "core",
  native_only: false,
});

test("tools fold by kind: select all or none, count, single tools when opened", () => {
  mocks.tools = [
    tool("list_tasks", "read"),
    tool("search_notes", "read"),
    tool("add_task", "write"),
    tool("delete_task", "approval"),
  ];
  openNewAgent("home");
  expect(screen.queryByText("list_tasks")).toBeNull(); // folded
  expect(screen.getByText("0/2")).toBeTruthy();
  expect(screen.getByText(/도구를 하나도 고르지 않았어요/)).toBeTruthy();
  fireEvent.click(screen.getByLabelText("읽기 모두 선택"));
  expect(screen.getByText("2/2")).toBeTruthy();
  expect(screen.queryByText(/도구를 하나도 고르지 않았어요/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "읽기 도구 펼치기" }));
  fireEvent.click(screen.getByLabelText("search_notes"));
  expect(screen.getByText("1/2")).toBeTruthy();
  const all = screen.getByLabelText("읽기 모두 선택") as HTMLInputElement;
  expect(all.indeterminate).toBe(true);
  fireEvent.click(screen.getByLabelText("쓰기 모두 선택"));
  fireEvent.click(screen.getByRole("button", { name: "만들기" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({ tools: ["list_tasks", "add_task"] }),
    expect.anything(),
  );
  // Select all again, then none.
  fireEvent.click(all);
  expect(screen.getByText("2/2")).toBeTruthy();
  fireEvent.click(all);
  expect(screen.getByText("0/2")).toBeTruthy();
});

test("the avatar is picked from a dropdown; a hand-typed one stays", () => {
  openNewAgent("home");
  selectValue(screen.getByLabelText("아바타"), "🎓");
  fireEvent.click(screen.getByRole("button", { name: "만들기" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({ avatar: "🎓" }),
    expect.anything(),
  );
  cleanup();
  render(<BotDialog agent={{ ...BOT, avatar: "🦄" }} onClose={() => {}} />);
  expect(screen.getByLabelText("아바타").textContent).toContain("🦄");
});
