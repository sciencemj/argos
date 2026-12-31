import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { clearStream, setRunState } from "./agentStream";
import type { Run } from "./api";
import { RunStatus } from "./runStatus";
import { english } from "./test-utils";

afterEach(() => {
  vi.useRealTimers();
  clearStream("r");
});

const label = (name?: string | null) =>
  name === "browser_open" ? "웹 열기" : "도구";
const show = (status: Run["status"] = "running") =>
  render(<RunStatus run={{ id: "r", status } as Run} toolLabel={label} />);

test("shows what the run is doing, and the general line without an event", () => {
  show();
  const says = (text: string) =>
    expect(screen.getByText(text)).toBeInTheDocument();
  says("답을 준비하는 중…");
  act(() => setRunState("r", "loading"));
  says("모델을 불러오는 중…");
  act(() => setRunState("r", "tool_prep", "browser_open"));
  says("도구 호출을 준비하는 중… · 웹 열기");
  act(() => setRunState("r", "redo"));
  says("도구 호출을 다시 쓰는 중…");
  act(() => setRunState("r", "something_new"));
  says("답을 준비하는 중…");
  act(() => setRunState("another", "writing"));
  says("답을 준비하는 중…");
});

test("counts the time spent thinking", () => {
  vi.useFakeTimers();
  setRunState("r", "thinking");
  show();
  const line = screen.getByText(/생각하는 중/);
  act(() => vi.advanceTimersByTime(3000));
  expect(line).toHaveTextContent("생각하는 중… 3초");
  act(() => vi.advanceTimersByTime(62_000));
  expect(line).toHaveTextContent("생각하는 중… 1분 5초");
});

test("a run that waits says for what", () => {
  setRunState("r", "tool", "browser_open");
  show("waiting_approval");
  expect(screen.getByText("승인을 기다리는 중…")).toBeInTheDocument();
  cleanup();
  show("repeating");
  expect(
    screen.getByText("같은 말이 반복되어 잠시 멈췄어요."),
  ).toBeInTheDocument();
});

test("counts the time in English", async () => {
  await english();
  const stream = await import("./agentStream");
  const own = await import("./runStatus");
  vi.useFakeTimers();
  stream.setRunState("r", "thinking");
  render(
    <own.RunStatus
      run={{ id: "r", status: "running" } as Run}
      toolLabel={label}
    />,
  );
  const line = screen.getByText(/Thinking/);
  act(() => vi.advanceTimersByTime(65_000));
  expect(line).toHaveTextContent("Thinking… 1 min 5 sec");
});
