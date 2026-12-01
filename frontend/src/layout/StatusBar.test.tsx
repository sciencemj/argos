import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { StatusBar } from "./StatusBar";

vi.mock("../api", () => ({
  usePendingApprovals: () => ({ data: [] }),
  useAgentSettings: () => ({ data: { default_agent: null } }),
  useICloud: () => ({ data: undefined }),
  useVaultSettings: () => ({ data: undefined }),
  useUsage: () => ({
    data: {
      providers: [
        {
          provider: "claude",
          state: "ok",
          plan: null,
          message: null,
          observed_at: null,
          windows: [{ name: "5h", used_percent: 40, resets_at: null }],
        },
      ],
      jobs_running: 0,
      jobs_today: 0,
    },
  }),
}));

beforeEach(() => localStorage.setItem("argos-language", "ko"));
afterEach(cleanup);

test("usage in the footer is a shortcut to the one detail view; no theme switch", () => {
  render(
    <MemoryRouter>
      <StatusBar link="open" />
    </MemoryRouter>,
  );
  const usage = screen.getByRole("link", { name: "사용량 자세히 보기" });
  expect(usage.getAttribute("href")).toBe("/settings#usage");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByRole("button", { name: /테마/ })).toBeNull();
});
