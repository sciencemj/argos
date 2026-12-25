import { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { handleMessage } from "./realtime";
import { stubApi } from "./test-utils";
import { showToast, Toaster } from "./toast";

const ADVICE = /Mac의 메모리가 많이 모자라요/;
const settings = { answer_tokens: 4096, stop_repeats: false };
let requests: Request[];

beforeEach(() => {
  requests = stubApi({
    "GET /api/v1/mlx/settings": settings,
    "PUT /api/v1/mlx/settings": settings,
  });
  render(
    <>
      <textarea aria-label="메시지" />
      <Toaster />
    </>,
  );
  screen.getByRole("textbox").focus();
  act(() => handleMessage(new QueryClient(), { type: "mlx.memory_short" }));
});

afterEach(() => {
  act(() => {
    window.dispatchEvent(new Event("pagehide")); // no toast crosses into the next test
  });
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const saved = async () => {
  const puts = requests.filter((r) => r.method === "PUT");
  expect(puts).toHaveLength(1);
  return puts[0].clone().json();
};

test("advice for a smaller Qwen4 leaves the focus and waits for the user", async () => {
  expect(screen.getByText(ADVICE)).toBeVisible();
  expect(screen.getByRole("textbox")).toHaveFocus();
  vi.useFakeTimers();
  act(() => vi.advanceTimersByTime(60_000));
  vi.useRealTimers();
  expect(screen.getByText(ADVICE)).toBeVisible();
  expect(requests).toHaveLength(0); // nothing is switched by itself

  const shrink = screen.getByRole("button", { name: "3.0 GB로 줄이기" });
  shrink.focus();
  fireEvent.click(shrink);
  expect(screen.getByRole("textbox")).toHaveFocus();
  expect(await screen.findByText(/^줄였어요/)).toBeVisible();
  expect(await saved()).toEqual({ ...settings, qwen4_pool: "3.0" });
});

test("closing the advice is remembered and changes nothing else", async () => {
  fireEvent.click(screen.getByRole("button", { name: "닫기" }));
  expect(screen.getByText(ADVICE)).not.toBeVisible();
  await vi.waitFor(async () =>
    expect(await saved()).toEqual({ ...settings, pool_notice_closed: true }),
  );
});

test("another notice covers the advice only for its time", () => {
  vi.useFakeTimers();
  const commit = vi.fn();
  act(() => showToast({ text: "지웠어요", undo: () => {}, commit }));
  expect(screen.getByText("지웠어요")).toBeVisible();
  // Advice that comes meanwhile takes no 되돌리기 away.
  act(() => handleMessage(new QueryClient(), { type: "mlx.memory_short" }));
  expect(screen.getByRole("button", { name: "되돌리기" })).toBeVisible();
  expect(commit).not.toHaveBeenCalled();
  act(() => vi.advanceTimersByTime(5000));
  expect(commit).toHaveBeenCalledOnce();
  expect(screen.getByText(ADVICE)).toBeVisible();
});
