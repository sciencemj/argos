import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { MlxModel } from "../api";
import { MlxModels } from "./MlxModels";

const qwen: MlxModel = {
  key: "qwen3.5-2b",
  label: "Qwen3.5-2B",
  repo: "mlx-community/Qwen3.5-2B-4bit",
  license: "Apache-2.0",
  size: 1_749_079_691,
  state: "absent",
  done: 0,
  error: null,
  supported: true,
  reason: null,
  active: false,
  loaded: false,
  chat: true,
};
const lfm: MlxModel = {
  ...qwen,
  key: "lfm3-1.7b",
  label: "LFM3-1.7B",
  repo: "LiquidAI/LFM3-1.7B-MLX-4bit",
  license: "LFM Open License",
  size: 991_059_565,
  supported: false,
  reason: "LFM3는 mlx-vlm이 필요해요",
};

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  refetch: vi.fn(),
  catalog: {
    available: true,
    reason: null as string | null,
    idle_unload: 60,
    models: [] as MlxModel[],
  },
  classifier: { provider: "ollama", model: "small:1b", enabled: true },
  save: {
    mutate: vi.fn(),
    isPending: false,
    isSuccess: false,
    error: null as unknown,
  },
  action: { mutate: vi.fn(), isPending: false, error: null as unknown },
}));
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  useMlxModels: () => mocks.query(),
  useClassifierSettings: () => ({ data: mocks.classifier }),
  useSaveClassifier: () => mocks.save,
  useMlxAction: () => mocks.action,
}));

afterEach(cleanup);
beforeEach(() => {
  localStorage.setItem("argos-language", "ko");
  mocks.catalog = {
    available: true,
    reason: null,
    idle_unload: 60,
    models: [lfm, qwen],
  };
  mocks.classifier = { provider: "ollama", model: "small:1b", enabled: true };
  mocks.refetch.mockReset();
  mocks.query.mockImplementation(() => ({
    data: mocks.catalog,
    isLoading: false,
    isError: false,
    isFetching: false,
    error: null,
    refetch: mocks.refetch,
  }));
  mocks.save.mutate.mockReset();
  mocks.action.mutate.mockReset();
});

test("off a Mac it only says why", () => {
  mocks.catalog = {
    ...mocks.catalog,
    available: false,
    reason: "Apple Silicon Mac에서만 써요",
  };
  render(<MlxModels />);
  expect(screen.getByText("Apple Silicon Mac에서만 써요")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "내려받기" })).toBeNull();
});

test("download starts only for supported models", () => {
  render(<MlxModels />);
  const buttons = screen.getAllByRole("button", { name: "내려받기" });
  expect(buttons).toHaveLength(1); // LFM3 is unsupported here
  expect(screen.getByText("LFM3는 mlx-vlm이 필요해요")).toBeTruthy();
  expect(
    (screen.getByRole("radio", { name: "LFM3-1.7B" }) as HTMLInputElement)
      .disabled,
  ).toBe(true);
  fireEvent.click(buttons[0]);
  expect(mocks.action.mutate).toHaveBeenCalledWith({
    key: "qwen3.5-2b",
    action: "download",
  });
});

test("a running download shows progress and can be cancelled", () => {
  mocks.catalog.models = [{ ...qwen, state: "downloading", done: 874_539_846 }];
  render(<MlxModels />);
  const bar = screen.getByRole("progressbar", {
    name: "Qwen3.5-2B 내려받는 중",
  });
  expect(bar.getAttribute("aria-valuenow")).toBe("50");
  expect(screen.getByText("0.9 GB / 1.7 GB")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "취소" }));
  expect(mocks.action.mutate).toHaveBeenCalledWith({
    key: "qwen3.5-2b",
    action: "cancel",
  });
});

test("a failed download shows the error and a retry", () => {
  mocks.catalog.models = [
    { ...qwen, state: "failed", error: "체크섬이 맞지 않아요" },
  ];
  render(<MlxModels />);
  expect(screen.getByText("체크섬이 맞지 않아요")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "다시 받기" }));
  expect(mocks.action.mutate).toHaveBeenCalledWith({
    key: "qwen3.5-2b",
    action: "download",
  });
});

test("picking a downloaded model saves it as the mlx classifier", () => {
  mocks.catalog.models = [lfm, { ...qwen, state: "ready" }];
  render(<MlxModels />);
  const save = screen.getByRole("button", {
    name: "저장",
  }) as HTMLButtonElement;
  fireEvent.click(screen.getByRole("radio", { name: "Qwen3.5-2B" }));
  fireEvent.click(save);
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    { provider: "mlx", model: "qwen3.5-2b" },
    expect.anything(),
  );
});

test("the active model is marked and turning it off saves no model", () => {
  mocks.classifier = { provider: "mlx", model: "qwen3.5-2b", enabled: true };
  mocks.catalog.models = [
    { ...qwen, state: "ready", active: true, loaded: true },
  ];
  render(<MlxModels />);
  expect(screen.getByText("사용 중")).toBeTruthy();
  expect(screen.getByText("메모리에 올라감")).toBeTruthy();
  const save = screen.getByRole("button", {
    name: "저장",
  }) as HTMLButtonElement;
  expect(save.disabled).toBe(true); // nothing changed
  fireEvent.click(screen.getByRole("radio", { name: /분류 끄기/ }));
  fireEvent.click(save);
  expect(mocks.save.mutate).toHaveBeenCalledWith(
    { provider: "mlx", model: null },
    expect.anything(),
  );
});

test("deleting asks first", () => {
  mocks.catalog.models = [{ ...qwen, state: "ready" }];
  render(<MlxModels />);
  fireEvent.click(screen.getByRole("button", { name: "삭제" }));
  expect(mocks.action.mutate).not.toHaveBeenCalled();
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByText(/Qwen3.5-2B 파일\(1.7 GB\)/)).toBeTruthy();
  fireEvent.click(within(dialog).getByRole("button", { name: "삭제" }));
  expect(mocks.action.mutate).toHaveBeenCalledWith({
    key: "qwen3.5-2b",
    action: "delete",
  });
});

test("English copy", () => {
  localStorage.setItem("argos-language", "en");
  render(<MlxModels />);
  expect(screen.getByRole("button", { name: "Download" })).toBeTruthy();
  expect(screen.getByText(/never leave this Mac/)).toBeTruthy();
});

test("a catalog that fails to load says so and can be retried", () => {
  mocks.query.mockImplementation(() => ({
    data: undefined,
    isLoading: false,
    isError: true,
    isFetching: false,
    error: new Error("서버에 연결할 수 없어요"),
    refetch: mocks.refetch,
  }));
  render(<MlxModels />);
  expect(screen.getByText("모델 목록을 불러오지 못했어요")).toBeTruthy();
  expect(screen.getByRole("alert").textContent).toBe("서버에 연결할 수 없어요");
  fireEvent.click(screen.getByRole("button", { name: "다시 시도" }));
  expect(mocks.refetch).toHaveBeenCalled();
});

test("the in-memory badge follows the runtime", () => {
  mocks.catalog.models = [{ ...qwen, state: "ready", loaded: true }];
  const { rerender } = render(<MlxModels />);
  expect(screen.getByText("메모리에 올라감")).toBeTruthy();
  mocks.catalog = {
    ...mocks.catalog,
    models: [{ ...qwen, state: "ready", loaded: false }],
  };
  rerender(<MlxModels />); // after the unload event refetched the catalog
  expect(screen.queryByText("메모리에 올라감")).toBeNull();
});

test("decision models are marked classification only", () => {
  mocks.catalog.models = [
    { ...qwen, key: "tev1-0.8b", label: "Tev1-0.8B", chat: false },
  ];
  render(<MlxModels />);
  expect(screen.getByText("분류 전용")).toBeTruthy();
});
