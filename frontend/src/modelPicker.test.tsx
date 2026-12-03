import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { agentInfo } from "./agents";
import { filterModels, ModelPicker } from "./composerBar";

const mocks = vi.hoisted(() => ({
  save: vi.fn(),
  error: null as Error | null,
  chat: {
    provider_id: "home" as string | null,
    model: "qwen3.5:9b" as string | null,
    effort: "medium",
    provider_name: "Home",
    resolved_model: "qwen3.5:9b",
    problem: null as string | null,
    provider_kind: "ollama",
    effort_supported: true,
  },
}));
const MODELS = [
  {
    provider_id: "home",
    provider_name: "Home",
    model: "qwen3.5:9b",
    remote: false,
    in_app: false,
  },
  {
    provider_id: "home",
    provider_name: "Home",
    model: "gemma4:e4b",
    remote: false,
    in_app: false,
  },
  {
    provider_id: "gpu",
    provider_name: "GPU",
    model: "llama3",
    remote: false,
    in_app: false,
  },
  {
    provider_id: "mlx",
    provider_name: "이 Mac (MLX)",
    model: "qwen3.5-2b",
    remote: false,
    label: "Qwen3.5-2B",
    in_app: true,
  },
];
vi.mock("./api", () => ({
  useChatSettings: () => ({ data: mocks.chat }),
  useSaveChatSettings: () => ({
    mutate: mocks.save,
    isPending: false,
    error: mocks.error,
  }),
  useChatModels: () => ({
    data: { models: MODELS, errors: [] },
    isLoading: false,
  }),
  useUpdateChannel: () => ({ mutate: vi.fn() }),
}));

beforeEach(() => {
  localStorage.setItem("argos-language", "ko");
  mocks.save.mockReset();
  // Saved: the mutation's onSuccess runs (the popover closes then).
  mocks.save.mockImplementation(
    (_body: unknown, options?: { onSuccess?: () => void }) =>
      options?.onSuccess?.(),
  );
  mocks.error = null;
  mocks.chat.problem = null;
  mocks.chat.provider_id = "home";
  mocks.chat.model = "qwen3.5:9b";
  mocks.chat.provider_kind = "ollama";
  mocks.chat.effort_supported = true;
});
afterEach(cleanup);

test("shows the current model and effort, searchable across connections", () => {
  render(<ModelPicker />);
  const button = screen.getByRole("button", { name: "채팅 모델" });
  expect(button.textContent).toContain("qwen3.5:9b");
  expect(button.textContent).toContain("중간");
  fireEvent.click(button);
  expect(screen.getAllByRole("option")).toHaveLength(4);
  fireEvent.change(screen.getByLabelText("모델 검색"), {
    target: { value: "gpu" },
  });
  const [only] = screen.getAllByRole("option");
  expect(only.textContent).toContain("llama3");
  fireEvent.click(only);
  expect(mocks.save).toHaveBeenCalledWith(
    {
      provider_id: "gpu",
      model: "llama3",
    },
    expect.anything(),
  );
});

test("reasoning effort is picked below the list", () => {
  render(<ModelPicker />);
  fireEvent.click(screen.getByRole("button", { name: "채팅 모델" }));
  expect(screen.getByRole("option", { selected: true }).textContent).toContain(
    "qwen3.5:9b",
  );
  fireEvent.click(screen.getByRole("button", { name: "높음" }));
  expect(mocks.save).toHaveBeenCalledWith({ effort: "high" });
});

test("nothing to run on: says so", () => {
  mocks.chat.problem = "기본 채팅 모델이 정해지지 않았어요";
  render(<ModelPicker />);
  fireEvent.click(screen.getByRole("button", { name: "채팅 모델" }));
  expect(screen.getByText("기본 채팅 모델이 정해지지 않았어요")).toBeTruthy();
});

test("filterModels matches model or connection name", () => {
  expect(filterModels(MODELS, "GEMMA").map((m) => m.model)).toEqual([
    "gemma4:e4b",
  ]);
  expect(filterModels(MODELS, " ")).toHaveLength(4);
  expect(filterModels(MODELS, "qwen3.5-2").map((m) => m.model)).toEqual([
    "qwen3.5-2b",
  ]); // by its label too
});

test("default chat is labelled as such, never as an agent called argos", () => {
  localStorage.setItem("argos-language", "ko");
  expect(agentInfo("_chat").name).toBe("기본 채팅");
  expect(agentInfo("_chat").initials).not.toBe("_C");
});

test("arrow keys move the highlight, Enter picks it", () => {
  render(<ModelPicker />);
  fireEvent.click(screen.getByRole("button", { name: "채팅 모델" }));
  const search = screen.getByRole("combobox", { name: "모델 검색" });
  const active = () =>
    document.getElementById(search.getAttribute("aria-activedescendant") ?? "");
  expect(active()?.textContent).toContain("qwen3.5:9b"); // starts on the current one
  fireEvent.keyDown(search, { key: "ArrowDown" });
  expect(active()?.textContent).toContain("gemma4:e4b");
  expect(active()?.dataset.active).toBe("true");
  fireEvent.keyDown(search, { key: "ArrowUp" });
  fireEvent.keyDown(search, { key: "ArrowUp" }); // wraps to the last
  expect(active()?.textContent).toContain("Qwen3.5-2B");
  fireEvent.keyDown(search, { key: "ArrowUp" });
  expect(active()?.textContent).toContain("llama3");
  fireEvent.keyDown(search, { key: "Enter" });
  expect(mocks.save).toHaveBeenCalledWith(
    {
      provider_id: "gpu",
      model: "llama3",
    },
    expect.anything(),
  );
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("typing restarts the highlight at the first match; Escape closes", () => {
  render(<ModelPicker />);
  fireEvent.click(screen.getByRole("button", { name: "채팅 모델" }));
  const search = screen.getByRole("combobox", { name: "모델 검색" });
  fireEvent.change(search, { target: { value: "e" } });
  const id = search.getAttribute("aria-activedescendant") ?? "";
  expect(document.getElementById(id)?.textContent).toContain("qwen3.5:9b");
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("in-app MLX models show their name and an MLX badge, and can be picked", () => {
  render(<ModelPicker />);
  fireEvent.click(screen.getByRole("button", { name: "채팅 모델" }));
  const option = screen.getByRole("option", { name: /Qwen3.5-2B/ });
  expect(option.textContent).toContain("이 Mac (MLX)");
  expect(option.textContent).toContain("MLX");
  expect(option.textContent).not.toContain("qwen3.5-2b");
  fireEvent.click(option);
  expect(mocks.save).toHaveBeenCalledWith(
    {
      provider_id: "mlx",
      model: "qwen3.5-2b",
    },
    expect.anything(),
  );
});

test("the picker says it is app-wide and can go back to automatic", () => {
  render(<ModelPicker />);
  const button = screen.getByRole("button", { name: "채팅 모델" });
  expect(button.title).toContain("모든 채팅의 기본 모델");
  fireEvent.click(button);
  expect(screen.getByText("앱 전체 기본 모델")).toBeTruthy();
  expect(screen.getByText(/모든 채널의 채팅에 적용돼요/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /자동/ }));
  expect(mocks.save).toHaveBeenCalledWith(
    { provider_id: null, model: null },
    expect.anything(),
  );
});

test("automatic shows where a message runs and checks no model", () => {
  mocks.chat.provider_id = null;
  mocks.chat.model = null;
  render(<ModelPicker />);
  fireEvent.click(screen.getByRole("button", { name: "채팅 모델" }));
  expect(
    screen.getByRole("button", { name: /자동/ }).getAttribute("aria-pressed"),
  ).toBe("true");
  expect(screen.queryByRole("option", { selected: true })).toBeNull();
  expect(screen.getByText("자동 → Home · qwen3.5:9b")).toBeTruthy();
});

test("reasoning effort is hidden where the adapter ignores it", () => {
  for (const kind of ["mlx", "anthropic", "google"]) {
    mocks.chat.provider_kind = kind;
    mocks.chat.effort_supported = false;
    render(<ModelPicker />);
    const button = screen.getByRole("button", { name: "채팅 모델" });
    expect(button.textContent).not.toContain("중간");
    fireEvent.click(button);
    expect(screen.queryByText("추론 수준")).toBeNull();
    expect(screen.queryByRole("button", { name: "높음" })).toBeNull();
    cleanup();
  }
});

test("a refused pick keeps the popover open and shows why", () => {
  // Not saved: onSuccess never runs, the mutation's error is shown.
  mocks.save.mockImplementation(() => {
    mocks.error = new Error("이 연결에 없는 모델이에요");
  });
  const { rerender } = render(<ModelPicker />);
  fireEvent.click(screen.getByRole("button", { name: "채팅 모델" }));
  fireEvent.click(screen.getByRole("option", { name: /llama3/ }));
  expect(mocks.save).toHaveBeenCalledWith(
    { provider_id: "gpu", model: "llama3" },
    expect.anything(),
  );
  rerender(<ModelPicker />);
  expect(screen.getAllByRole("option").length).toBeGreaterThan(0); // still open
  expect(screen.getByText("이 연결에 없는 모델이에요")).toBeTruthy();
});

test("a saved pick closes the popover", () => {
  render(<ModelPicker />);
  fireEvent.click(screen.getByRole("button", { name: "채팅 모델" }));
  fireEvent.click(screen.getByRole("option", { name: /llama3/ }));
  expect(screen.queryByRole("option")).toBeNull();
});
