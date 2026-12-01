import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ChatModelSection } from "./ChatModelSettings";

const mocks = vi.hoisted(() => ({
  save: vi.fn(),
  chat: {
    provider_id: "home" as string | null,
    model: "qwen3.5:9b" as string | null,
    effort: null,
    provider_name: "Home" as string | null,
    resolved_model: "qwen3.5:9b" as string | null,
    problem: null as string | null,
    provider_kind: "ollama" as string | null,
    effort_supported: true,
  },
}));
vi.mock("../api", () => ({
  useChatSettings: () => ({ data: mocks.chat }),
  useChatModels: () => ({
    data: {
      models: [
        {
          provider_id: "home",
          provider_name: "Home",
          model: "qwen3.5:9b",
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
      ],
      errors: [],
    },
  }),
  useSaveChatSettings: () => ({
    mutate: mocks.save,
    isPending: false,
    error: null,
  }),
}));

beforeEach(() => {
  localStorage.setItem("argos-language", "ko");
  mocks.save.mockReset();
  Object.assign(mocks.chat, {
    provider_id: "home",
    model: "qwen3.5:9b",
    provider_name: "Home",
    resolved_model: "qwen3.5:9b",
    problem: null,
    provider_kind: "ollama",
    effort_supported: true,
  });
});
afterEach(cleanup);

test("settings use the composer's chooser and say the pick is app-wide", () => {
  render(<ChatModelSection />);
  expect(screen.getByText(/앱 전체 설정이에요/)).toBeTruthy();
  expect(screen.getAllByRole("option")).toHaveLength(3); // every connection's models
  expect(screen.getByRole("option", { selected: true }).textContent).toContain(
    "qwen3.5:9b",
  );
  fireEvent.click(screen.getByRole("option", { name: /Qwen3.5-2B/ }));
  expect(mocks.save).toHaveBeenCalledWith(
    {
      provider_id: "mlx",
      model: "qwen3.5-2b",
    },
    expect.anything(),
  );
  expect(screen.getByRole("button", { name: "높음" })).toBeTruthy();
});

test("automatic shows the connection and model it resolves to", () => {
  Object.assign(mocks.chat, { provider_id: null, model: null });
  render(<ChatModelSection />);
  expect(screen.getByText("자동 → Home · qwen3.5:9b")).toBeTruthy();
});

test("automatic with a classifier that cannot chat (Tev1 or off) says why", () => {
  Object.assign(mocks.chat, {
    provider_id: null,
    model: null,
    provider_name: null,
    resolved_model: null,
    problem: "기본 채팅 모델이 정해지지 않았어요",
    provider_kind: null,
    effort_supported: false,
  });
  render(<ChatModelSection />);
  expect(screen.getByRole("alert").textContent).toBe(
    "기본 채팅 모델이 정해지지 않았어요",
  );
  expect(screen.queryByText("추론 수준")).toBeNull();
});

test("in-app MLX: no reasoning effort", () => {
  Object.assign(mocks.chat, {
    provider_id: "mlx",
    model: "qwen3.5-2b",
    provider_name: "이 Mac (MLX)",
    resolved_model: "qwen3.5-2b",
    provider_kind: "mlx",
    effort_supported: false,
  });
  render(<ChatModelSection />);
  expect(screen.queryByText("추론 수준")).toBeNull();
});
