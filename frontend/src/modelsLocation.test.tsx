import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { ModelsLocation } from "./api";
import { spaces } from "./fixtures";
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
