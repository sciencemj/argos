import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { handleBrowser } from "./browserStore";
import { spaces } from "./fixtures";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => {
  vi.unstubAllGlobals();
});

const state = {
  type: "state" as const,
  installed: true,
  installing: false,
  open: true,
  url: "https://example.com/",
  title: "Example",
  action: "누르는 중",
  controlled: false,
  run_id: "r1",
  space_id: "s-algo",
};

test("shows the agent's browser when it opens, and stops it", async () => {
  const requests = stubApi({
    "GET /api/v1/spaces": spaces,
    "POST /api/v1/runs/r1/cancel": {},
    "DELETE /api/v1/browser": { ...state, open: false },
  });
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  const panel = () =>
    screen.queryByRole("complementary", { name: "에이전트 브라우저" });
  expect(panel()).not.toBeInTheDocument();
  act(() => {
    handleBrowser(state);
    handleBrowser({ type: "frame", data: "Zm9v" });
  });
  // Small in the conversation first; pressing it opens the panel.
  expect(panel()).not.toBeInTheDocument();
  fireEvent.click(
    await screen.findByRole("button", { name: "에이전트 브라우저 크게 보기" }),
  );
  expect(panel()).toHaveTextContent("https://example.com/");
  expect(screen.getByRole("button", { name: "내가 하기" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "중지하고 닫기" }));
  await vi.waitFor(() => {
    const sent = requests.map((r) => `${r.method} ${new URL(r.url).pathname}`);
    expect(sent).toContain("POST /api/v1/runs/r1/cancel");
    expect(sent).toContain("DELETE /api/v1/browser");
  });
  act(() => handleBrowser({ ...state, controlled: true, action: "" }));
  expect(screen.getByRole("button", { name: "이어서 해" })).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "주소" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "접기" }));
  expect(panel()).not.toBeInTheDocument();
});
