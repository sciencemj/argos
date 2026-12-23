import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { localProvider, spaces } from "./fixtures";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

const card = () => screen.queryByRole("region", { name: "처음 설정" });

test("guides the first run, says v0.3 data was not imported, and can be skipped", async () => {
  stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/providers": [],
    "GET /api/v1/health": { status: "ok", version: "0.4.0", legacy_db: true },
  });
  renderApp("/today");
  expect(
    await screen.findByRole("link", { name: "모델 연결" }),
  ).toBeInTheDocument();
  expect(screen.getByText(/v0\.3 데이터는 그대로 있어요/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "건너뛰기" }));
  expect(card()).not.toBeInTheDocument();
});

test("stays away once a model and a space of the user's own exist", async () => {
  const requests = stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/providers": [localProvider],
    "GET /api/v1/health": { status: "ok", version: "0.4.0", legacy_db: false },
  });
  renderApp("/today");
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.endsWith("/providers"))).toBe(true),
  );
  expect(card()).not.toBeInTheDocument();
});
