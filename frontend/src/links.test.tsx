import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { openable } from "./links";
import { Markdown } from "./markdown";
import { Toaster } from "./toast";

afterEach(() => {
  act(() => {
    window.dispatchEvent(new Event("pagehide")); // no toast crosses into the next test
  });
  vi.unstubAllGlobals();
  delete (window as { __TAURI__?: unknown }).__TAURI__;
});

const page = (text: string) =>
  render(
    <>
      <Markdown text={text} />
      <Toaster />
    </>,
  );

test("only absolute http(s) and mailto links can be opened outside", () => {
  expect(openable("https://example.com/a")?.host).toBe("example.com");
  expect(openable("mailto:a@example.com")).not.toBeNull();
  for (const bad of [
    "file:///etc/passwd",
    "/settings",
    "argos://x",
    "https://",
  ])
    expect(openable(bad)).toBeNull();
});

test("a link click shows its address and waits for copy or open", async () => {
  const opened = vi.fn();
  vi.stubGlobal("open", opened);
  const copied = vi.fn(() => Promise.resolve());
  Object.assign(navigator, { clipboard: { writeText: copied } });
  const long = `https://docs.example.com/${"very-long-path/".repeat(12)}?q=1`;
  page(`[문서](${long}) 보기`);
  const link = screen.getByRole("link", { name: "문서" });
  expect(link).not.toHaveAttribute("href");
  link.focus();
  fireEvent.click(link);
  expect(opened).not.toHaveBeenCalled(); // never opened by the click itself

  const dialog = screen.getByRole("dialog", {
    name: "바깥 링크예요. 열기 전에 주소를 확인해 주세요.",
  });
  expect(dialog).toHaveTextContent("docs.example.com"); // the host, on its own line
  expect(dialog).toHaveTextContent(long); // and the whole address, wrapped
  expect(screen.getByRole("button", { name: "주소 복사" })).toHaveFocus();
  fireEvent.keyDown(dialog, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(link).toHaveFocus();

  fireEvent.keyDown(link, { key: "Enter" }); // the keyboard opens it too
  fireEvent.click(screen.getByRole("button", { name: "주소 복사" }));
  expect(copied).toHaveBeenCalledWith(long);
  expect(await screen.findByText("주소를 복사했어요.")).toBeInTheDocument();

  fireEvent.click(link);
  // Time passing does not take the choice away.
  vi.useFakeTimers();
  act(() => vi.advanceTimersByTime(60_000));
  vi.useRealTimers();
  fireEvent.click(screen.getByRole("button", { name: "새 창에서 열기" }));
  expect(opened).toHaveBeenCalledWith(long, "_blank", "noopener,noreferrer");
});

test("in the desktop app the link goes to the app's checked opener", () => {
  const invoke = vi.fn(() => Promise.resolve());
  (window as { __TAURI__?: unknown }).__TAURI__ = { core: { invoke } };
  page("[메일](mailto:a@example.com)");
  fireEvent.click(screen.getByRole("link", { name: "메일" }));
  fireEvent.click(screen.getByRole("button", { name: "새 창에서 열기" }));
  expect(invoke).toHaveBeenCalledWith("open_external", {
    url: "mailto:a@example.com",
  });
});

test("an address that cannot be opened can only be copied", () => {
  page("[설정](/settings)");
  fireEvent.click(screen.getByRole("link", { name: "설정" }));
  expect(
    screen.getByRole("dialog", {
      name: "열 수 없는 주소예요. 복사만 할 수 있어요.",
    }),
  ).toHaveTextContent("/settings");
  expect(screen.getByRole("button", { name: "주소 복사" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "새 창에서 열기" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "닫기" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});
