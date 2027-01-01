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
    "PATCH /api/v1/mlx/settings": settings,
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
  const puts = requests.filter((r) => r.method === "PATCH");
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
  expect(await saved()).toEqual({ qwen4_pool: "3.0" });
});

test("closing the advice is remembered and changes nothing else", async () => {
  fireEvent.click(screen.getByRole("button", { name: "닫기" }));
  expect(screen.getByText(ADVICE)).not.toBeVisible();
  await vi.waitFor(async () =>
    expect(await saved()).toEqual({ pool_notice_closed: true }),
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

test("⌘Z takes back what the toast offers, except in a field", () => {
  const undo = vi.fn();
  const commit = vi.fn();
  const press = (el: Element, more = {}) =>
    fireEvent.keyDown(el, { key: "z", code: "KeyZ", metaKey: true, ...more });
  expect(press(document.body)).toBe(true); // nothing to take back: the key is left alone
  act(() => showToast({ text: "지웠어요", undo, commit }));
  expect(press(screen.getByRole("textbox"))).toBe(true); // typing has its own undo
  press(document.body, { shiftKey: true });
  press(document.body, { key: ";" }); // Dvorak: another letter in Z's place
  expect(undo).not.toHaveBeenCalled();

  expect(press(document.body, { key: "ㅋ" })).toBe(false);
  expect(undo).toHaveBeenCalledOnce();
  expect(commit).not.toHaveBeenCalled();
  press(document.body);
  expect(undo).toHaveBeenCalledOnce();
});

test("⌘Z works from the checkbox that was just ticked", () => {
  const undo = vi.fn();
  render(<input type="checkbox" aria-label="할 일" />);
  act(() => showToast({ text: "끝냈어요", undo }));
  fireEvent.keyDown(screen.getByRole("checkbox"), { key: "z", ctrlKey: true });
  expect(undo).toHaveBeenCalledOnce();
});
