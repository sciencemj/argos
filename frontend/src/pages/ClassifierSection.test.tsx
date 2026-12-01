import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { selectValue } from "../test-select";
import { ClassifierSection, settingsTab, tabAfterKey } from "./SettingsPage";

type Ollama = {
  name: string;
  remote: boolean;
  parameter_size: string | null;
  decision: boolean;
};

const mocks = vi.hoisted(() => ({
  save: {
    mutate: vi.fn(),
    isPending: false,
    isSuccess: false,
    error: null as unknown,
  },
  classifier: {
    provider: "ollama" as "ollama" | "hermes" | "mlx",
    model: "small:1b",
    source: "app",
    enabled: true,
    title_model: "",
    title_mode: "parallel",
    provider_id: "home",
  },
  ollama: {} as Record<string, Ollama[]>,
  modelsFor: vi.fn(),
  mlx: [] as object[],
}));

const mlxModel = (key: string, label: string, extra: object = {}) => ({
  key,
  label,
  repo: `x/${key}`,
  license: "Apache-2.0",
  size: 1e9,
  state: "ready",
  done: 1e9,
  error: null,
  supported: true,
  reason: null,
  active: false,
  loaded: false,
  chat: true,
  ...extra,
});
const ollama = (name: string, extra: Partial<Ollama> = {}): Ollama => ({
  name,
  remote: false,
  parameter_size: null,
  decision: false,
  ...extra,
});

vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  useClassifierSettings: () => ({ data: mocks.classifier }),
  useOllamaModels: (providerId?: string) => {
    mocks.modelsFor(providerId);
    return {
      data: { reachable: true, models: mocks.ollama[providerId ?? ""] ?? [] },
      refetch: vi.fn(),
    };
  },
  useSaveClassifier: () => mocks.save,
  useMlxModels: () => ({
    data: { available: true, reason: null, idle_unload: 60, models: mocks.mlx },
  }),
  useProviders: () => ({
    data: [
      {
        id: "home",
        name: "Home",
        kind: "ollama",
        locality: "device",
        is_default: true,
      },
      {
        id: "gpu",
        name: "GPU",
        kind: "ollama",
        locality: "network",
        is_default: false,
      },
      {
        id: "lm",
        name: "LM",
        kind: "openai",
        locality: "network",
        is_default: false,
      },
    ],
  }),
}));

afterEach(cleanup);
beforeEach(() => {
  localStorage.setItem("argos-language", "ko");
  mocks.save.mutate.mockReset();
  mocks.modelsFor.mockReset();
  Object.assign(mocks.classifier, {
    provider: "ollama",
    model: "small:1b",
    enabled: true,
    title_model: "",
    provider_id: "home",
  });
  mocks.ollama = {
    home: [
      ollama("small:1b"),
      ollama("tev1:0.8b", { decision: true }),
      ollama("gpt-oss:120b-cloud", { remote: true }),
    ],
    gpu: [ollama("gemma4:e4b")],
  };
  mocks.mlx = [
    mlxModel("qwen3.5-2b", "Qwen3.5-2B"),
    mlxModel("tev1-0.8b", "Tev1-0.8B", { chat: false }),
    mlxModel("tev1-4b", "Tev1-4B", { chat: false, state: "absent" }),
    mlxModel("lfm3-1.7b", "LFM3-1.7B", { supported: false }),
  ];
});

const radios = () =>
  screen
    .getAllByRole("radio")
    .filter((r) => (r as HTMLInputElement).name === "classifier-model")
    .map((r) => (r as HTMLInputElement).value);

test("one card lists downloaded MLX models, Ollama models and one Off", () => {
  render(<ClassifierSection />);
  expect(screen.getAllByRole("region", { name: "인박스 분류" })).toHaveLength(
    1,
  );
  expect(radios()).toEqual([
    "mlx:qwen3.5-2b",
    "mlx:tev1-0.8b",
    "small:1b",
    "tev1:0.8b",
    "gpt-oss:120b-cloud",
    "",
  ]); // not downloaded or not runnable here: left out
  expect(screen.getAllByText("분류 끄기")).toHaveLength(1);
  expect(screen.getAllByRole("button", { name: "저장" })).toHaveLength(1);
});

test("the place badge comes from the connection and the model", () => {
  render(<ClassifierSection />);
  const badge = (name: RegExp) =>
    screen.getByRole("radio", { name }).closest("label")?.textContent ?? "";
  expect(badge(/Qwen3.5-2B/)).toContain("이 기기");
  expect(badge(/small:1b/)).toContain("이 기기");
  // A cloud model on a local Ollama server leaves this device.
  expect(badge(/gpt-oss:120b-cloud/)).toContain("클라우드");
  expect(badge(/gpt-oss:120b-cloud/)).not.toContain("이 기기");
  selectValue(screen.getByLabelText("Ollama 연결"), "gpu");
  expect(badge(/gemma4:e4b/)).toContain("내 네트워크");
});

test("a cloud pick warns on the card itself, already selected or not", () => {
  mocks.classifier.model = "gpt-oss:120b-cloud";
  render(<ClassifierSection />);
  expect(screen.getByRole("alert").textContent).toContain(
    "클라우드 모델이에요",
  );
  fireEvent.click(screen.getByRole("radio", { name: /small:1b/ }));
  expect(screen.queryByRole("alert")).toBeNull();
});

test("picking an MLX model saves provider mlx with its key", () => {
  render(<ClassifierSection />);
  fireEvent.click(screen.getByRole("radio", { name: /Qwen3.5-2B/ }));
  expect(
    screen.getByText("LMS 알림 요약:").parentElement?.textContent,
  ).toContain("Qwen3.5-2B");
  fireEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    { provider: "mlx", model: "qwen3.5-2b" },
    expect.anything(),
  );
});

test("Tev1 on MLX: no title model, and never advertised for summaries", () => {
  render(<ClassifierSection />);
  fireEvent.click(screen.getByRole("radio", { name: /Tev1-0.8B/ }));
  expect(screen.queryByLabelText("제목 모델")).toBeNull();
  expect(screen.getByText(/원문에서 날짜만 뺀 글이 돼요/)).toBeTruthy();
  const summary = screen.getByText("LMS 알림 요약:").parentElement?.textContent;
  expect(summary).toContain("안 함");
  expect(summary).not.toContain("Tev1");
});

test("an Ollama decision model shows the title model, which also summarizes", () => {
  render(<ClassifierSection />);
  fireEvent.click(screen.getByRole("radio", { name: /tev1:0.8b/ }));
  const title = screen.getByLabelText("제목 모델");
  const summary = () =>
    screen.getByText("LMS 알림 요약:").parentElement?.textContent ?? "";
  expect(summary()).toContain("제목 모델을 고르면");
  selectValue(title, "small:1b");
  expect(summary()).toContain("small:1b");
  fireEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    {
      provider: "ollama",
      model: "tev1:0.8b",
      title_model: "small:1b",
      title_mode: "parallel",
      provider_id: "home",
    },
    expect.anything(),
  );
});

test("a chat model hides the title model", () => {
  render(<ClassifierSection />);
  expect(screen.queryByLabelText("제목 모델")).toBeNull();
});

test("saves an Ollama model on the chosen connection", () => {
  render(<ClassifierSection />);
  const select = screen.getByLabelText("Ollama 연결");
  fireEvent.click(select);
  expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
    "Home",
    "GPU",
  ]); // only Ollama connections
  fireEvent.click(screen.getByRole("option", { name: "GPU" }));
  expect(mocks.modelsFor).toHaveBeenLastCalledWith("gpu");
  fireEvent.click(screen.getByRole("radio", { name: /gemma4:e4b/ }));
  fireEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({
      provider: "ollama",
      model: "gemma4:e4b",
      title_model: "", // a chat model leaves no stale title model behind
      provider_id: "gpu",
    }),
    expect.anything(),
  );
});

test("the active MLX model is selected; Off saves no model and keeps the engine", () => {
  Object.assign(mocks.classifier, { provider: "mlx", model: "qwen3.5-2b" });
  render(<ClassifierSection />);
  expect(
    (screen.getByRole("radio", { name: /Qwen3.5-2B/ }) as HTMLInputElement)
      .checked,
  ).toBe(true);
  expect(
    (screen.getByRole("button", { name: "저장" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true); // nothing changed
  fireEvent.click(screen.getByRole("radio", { name: /분류 끄기/ }));
  expect(
    screen.getByText("LMS 알림 요약:").parentElement?.textContent,
  ).toContain("꺼짐");
  fireEvent.click(screen.getByRole("button", { name: "저장" }));
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    { model: null, provider_id: "home" },
    expect.anything(),
  );
});

test("a chat model summarizes itself, not a stale title model", () => {
  Object.assign(mocks.classifier, { model: "small:1b", title_model: "big:9b" });
  render(<ClassifierSection />);
  expect(
    screen.getByText("LMS 알림 요약:").parentElement?.textContent,
  ).toContain("small:1b");
  expect(
    screen.getByText("LMS 알림 요약:").parentElement?.textContent,
  ).not.toContain("big:9b");
});

test("with MLX picked, changing only the Ollama connection is not a change", () => {
  Object.assign(mocks.classifier, { provider: "mlx", model: "qwen3.5-2b" });
  render(<ClassifierSection />);
  selectValue(screen.getByLabelText("Ollama 연결"), "gpu");
  const save = screen.getByRole("button", {
    name: "저장",
  }) as HTMLButtonElement;
  expect(save.disabled).toBe(true); // nothing would be saved: the connection is not sent
  // Picking an Ollama model on it saves both.
  fireEvent.click(screen.getByRole("radio", { name: /gemma4:e4b/ }));
  expect(save.disabled).toBe(false);
  fireEvent.click(save);
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    expect.objectContaining({ model: "gemma4:e4b", provider_id: "gpu" }),
    expect.anything(),
  );
});

test("hermes: no list and no save", () => {
  mocks.classifier.provider = "hermes";
  render(<ClassifierSection />);
  expect(screen.queryByLabelText("Ollama 연결")).toBeNull();
  expect(screen.queryByRole("radio")).toBeNull();
  expect(screen.queryByRole("button", { name: "저장" })).toBeNull();
});

test("English copy", () => {
  localStorage.setItem("argos-language", "en");
  render(<ClassifierSection />);
  expect(screen.getAllByText("This device").length).toBeGreaterThan(0);
  expect(screen.getByText("Cloud")).toBeTruthy();
  expect(screen.getByText("LMS notice summaries:")).toBeTruthy();
});

test("settings tab from ?tab= or an old #anchor", () => {
  expect(settingsTab("", "")).toBe("agents");
  expect(settingsTab("tab=system", "")).toBe("system");
  expect(settingsTab("tab=bogus", "#calendar-conflicts")).toBe("integrations");
  expect(settingsTab("", "#work")).toBe("system");
  expect(settingsTab("", "#usage")).toBe("agents");
});

test("arrow keys move between settings tabs, wrapping", () => {
  expect(tabAfterKey("agents", "ArrowRight")).toBe("integrations");
  expect(tabAfterKey("system", "ArrowRight")).toBe("agents");
  expect(tabAfterKey("agents", "ArrowLeft")).toBe("system");
  expect(tabAfterKey("integrations", "End")).toBe("system");
  expect(tabAfterKey("system", "Home")).toBe("agents");
  expect(tabAfterKey("agents", "Enter")).toBeNull();
});
