import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { StatusBar } from "./StatusBar";

vi.mock("../api", () => ({
  usePendingApprovals: () => ({ data: [{ id: "a" }] }),
  useICloud: () => ({ data: undefined }),
  useVaultSettings: () => ({ data: undefined }),
}));

beforeEach(() => localStorage.setItem("argos-language", "ko"));
afterEach(cleanup);

test("the footer keeps the link, approvals and sync: no agent usage or theme switch", () => {
  render(
    <MemoryRouter>
      <StatusBar link="open" />
    </MemoryRouter>,
  );
  expect(screen.getByRole("link", { name: /승인 대기/ })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "사용량 자세히 보기" })).toBeNull();
  expect(screen.queryByText("기본")).toBeNull();
  expect(screen.queryByRole("button", { name: /테마/ })).toBeNull();
});
