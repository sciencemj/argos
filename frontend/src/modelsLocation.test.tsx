import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { ModelsLocation } from "./api";
import { spaces } from "./fixtures";
import { JobProgress } from "./pages/settings/JobProgress";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => vi.unstubAllGlobals());

const location = (over: Partial<ModelsLocation>): ModelsLocation => ({
  path: "/data/models",
  default_path: "/data/models",
  is_default: true,
  missing: false,
  size: 3e9,
  job_id: null,
  ...over,
});

const stub = (shown: ModelsLocation) =>
  stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [],
    "GET /api/v1/approvals": [],
    "GET /api/v1/health": { status: "ok", version: "x" },
    "GET /api/v1/providers": [],
    "GET /api/v1/bots": [],
    "GET /api/v1/mlx/models": { unavailable: null, models: [] },
    "GET /api/v1/mlx/location": shown,
    "PUT /api/v1/mlx/location": location({ path: "/Volumes/T7/models" }),
  });

const puts = (requests: Request[]) =>
  Promise.all(
    requests
      .filter((r) => r.method === "PUT" && r.url.endsWith("/mlx/location"))
      .map((r) => r.clone().json()),
  );

test("a new place asks whether to move the downloaded models", async () => {
  const requests = stub(location({}));
  renderApp("/settings");
  expect(await screen.findByText("/data/models")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "바꾸기" }));
  fireEvent.change(screen.getByLabelText("새 저장 위치"), {
    target: { value: " /Volumes/T7/models " },
  });
  fireEvent.click(screen.getByRole("button", { name: "다음" }));
  fireEvent.click(await screen.findByRole("button", { name: "옮기기" }));
  await vi.waitFor(async () =>
    expect(await puts(requests)).toEqual([
      { path: "/Volumes/T7/models", move: true },
    ]),
  );
});

test("a missing place says so and going back to the default only switches", async () => {
  const requests = stub(
    location({ path: "/Volumes/T7/models", is_default: false, missing: true }),
  );
  renderApp("/settings");
  expect(await screen.findByText(/이 폴더를 찾을 수 없어요/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "기본 위치로" }));
  await vi.waitFor(async () =>
    expect(await puts(requests)).toEqual([{ path: null, move: false }]),
  );
});

test("download progress shows a bar, one decimal and the sizes", () => {
  render(
    <JobProgress
      label="받는 중"
      job={{
        id: "j",
        name: "모델 받기",
        kind: "download",
        status: "running",
        started_at: "2026-12-24T00:00:00Z",
        finished_at: null,
        error: null,
        done: 1_234_000_000,
        total: 3_000_000_000,
      }}
    />,
  );
  expect(screen.getByText("받는 중 41.1% · 1.2 GB / 3.0 GB")).toBeTruthy();
  expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe(
    "41",
  );
});

test("several downloaded models go in one delete after a confirm listing them", async () => {
  const requests = stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [],
    "GET /api/v1/approvals": [],
    "GET /api/v1/health": { status: "ok", version: "x" },
    "GET /api/v1/providers": [],
    "GET /api/v1/bots": [],
    "GET /api/v1/mlx/models": { unavailable: null, models: [] },
    "GET /api/v1/mlx/location": location({}),
    "GET /api/v1/mlx/downloaded": [
      {
        store: "mlx",
        key: "q",
        label: "Qwen3.5-2B",
        kind: "chat",
        size: 1.7e9,
        used_by: "connection",
      },
      {
        store: "mlx",
        key: "q8",
        label: "Qwen3.5-2B 8비트",
        kind: "chat",
        size: 2.7e9,
        used_by: null,
      },
      {
        store: "mlx-voice",
        key: "w",
        label: "Whisper",
        kind: "voice",
        size: 0.4e9,
        used_by: null,
      },
    ],
    "POST /api/v1/mlx/downloaded/delete": [],
  });
  renderApp("/settings");
  fireEvent.click(
    await screen.findByRole("button", { name: "받은 모델 정리" }),
  );
  const inUse = await screen.findByRole("checkbox", {
    name: /Qwen3.5-2B\s?대화/,
  });
  expect(inUse).toBeDisabled();
  expect(screen.getByText(/켜진 연결의 기본 모델/)).toBeTruthy();
  fireEvent.click(screen.getByRole("checkbox", { name: /8비트/ }));
  fireEvent.click(screen.getByRole("checkbox", { name: /Whisper/ }));
  expect(screen.getByText("2개 · 3.1 GB")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "지우기" }));
  const confirm = await screen.findByRole("dialog", {
    name: "모델 2개를 지울까요?",
  });
  expect(confirm.textContent).toContain("Qwen3.5-2B 8비트 (2.7 GB)");
  expect(confirm.textContent).toContain("3.1 GB를 비워요");
  fireEvent.click(within(confirm).getByRole("button", { name: "지우기" }));
  await vi.waitFor(async () => {
    const sent = requests.filter((r) =>
      r.url.endsWith("/mlx/downloaded/delete"),
    );
    expect(await Promise.all(sent.map((r) => r.clone().json()))).toEqual([
      {
        models: [
          { store: "mlx", key: "q8" },
          { store: "mlx-voice", key: "w" },
        ],
      },
    ]);
  });
});
