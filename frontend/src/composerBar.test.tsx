import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Channel } from "./api";
import { ContextRing, contextUsage, PermissionSelect } from "./composerBar";
import { selectValue } from "./test-select";

const mocks = vi.hoisted(() => ({
  update: vi.fn(),
  appMode: "auto_edit" as "auto_edit" | "ask",
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  useConfig: () => ({ data: { permission_mode: mocks.appMode } }),
  useUpdateChannel: () => ({
    mutate: mocks.update,
    isPending: false,
    error: null,
  }),
}));

const channel = (permission_mode: "auto_edit" | "ask" | null) =>
  ({ id: "c1", permission_mode }) as unknown as Channel;

beforeEach(() => {
  localStorage.setItem("argos-language", "ko");
  mocks.update.mockReset();
  mocks.appMode = "auto_edit";
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("a channel without its own mode follows the app default and says so", () => {
  mocks.appMode = "ask";
  render(<PermissionSelect channel={channel(null)} />);
  const select = screen.getByLabelText("실행 권한");
  expect(select.textContent).toContain("기본값 · Ask");
  selectValue(select, "auto_edit");
  expect(mocks.update).toHaveBeenCalledWith({
    id: "c1",
    permission_mode: "auto_edit",
  });
});

test("an overridden channel can go back to the app default", () => {
  render(<PermissionSelect channel={channel("ask")} />);
  const select = screen.getByLabelText("실행 권한");
  expect(select.textContent).toContain("Ask");
  expect(select.textContent).not.toContain("기본값");
  selectValue(select, "inherit");
  expect(mocks.update).toHaveBeenCalledWith({
    id: "c1",
    permission_mode: null,
  });
});

test("context usage uses the backend's window", () => {
  const small = contextUsage(0, "native");
  expect(small.window).toBe(32_000);
  expect(small.tokens).toBe(3000); // the system share alone
  expect(contextUsage(0, "claude_code").window).toBe(200_000);
  expect(contextUsage(1e9, "native").ratio).toBe(1);
});

test("the ring warns near the limit", () => {
  render(<ContextRing chars={80_000} backend="native" />);
  const ring = screen.getByRole("img");
  expect(ring.getAttribute("title")).toMatch(/tokens · \d+%/);
  expect(ring.className).toContain("text-warn");
});

test("the ring stays hidden while the context is nearly empty", () => {
  render(<ContextRing chars={0} backend="claude_code" />);
  expect(screen.queryByRole("img")).toBeNull();
});
