import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { connectBrowser, handleBrowser, sendBrowser } from "./browserStore";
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
  height: 700,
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

test("the agent's pointer moves to each press and hides while the user drives", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser(state);
    handleBrowser({ type: "pointer", x: 100, y: 70 });
  });
  const pointer = await screen.findByTestId("agent-pointer"); // on the small laptop
  expect(pointer).toHaveStyle({ left: "10%", top: "10%" });
  act(() => handleBrowser({ type: "pointer", x: 500, y: 350 }));
  // The same element, so it moves there instead of appearing.
  expect(screen.getByTestId("agent-pointer")).toBe(pointer);
  expect(pointer).toHaveStyle({ left: "50%", top: "50%" });
  act(() => handleBrowser({ ...state, controlled: true, action: "" }));
  expect(screen.queryByTestId("agent-pointer")).not.toBeInTheDocument();
});

test("a press on a taller page lands where it was made", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser({ ...state, height: 1400 });
    handleBrowser({ type: "pointer", x: 100, y: 1400 });
  });
  const pointer = await screen.findByTestId("agent-pointer");
  expect(pointer).toHaveStyle({ left: "10%", top: "100%" });
  // The small laptop shows the part of the page around it: here its lower half.
  expect(pointer.parentElement).toHaveStyle({ translate: "0 -50%" });
  act(() => handleBrowser({ ...state, height: 900 }));
  expect(screen.queryByTestId("agent-pointer")).not.toBeInTheDocument();
});

test("what the user does in the browser says which space they are in", () => {
  const sent: unknown[] = [];
  class Socket {
    static OPEN = 1;
    readyState = 1;
    send = (text: string) => sent.push(JSON.parse(text));
    close = () => {};
  }
  vi.stubGlobal("WebSocket", Socket);
  const stop = connectBrowser();
  const from = (path: string) => {
    history.replaceState(null, "", path);
    sendBrowser({ type: "goto", url: "example.com" });
    return (sent.at(-1) as { space_id: unknown }).space_id;
  };
  handleBrowser({ ...state, space_id: "s-algo" });
  expect(from("/argos/s/s-diary?tab=tasks")).toBe("s-diary");
  expect(from("/argos/today")).toBe("s-algo"); // whose conversation opened it
  handleBrowser({ ...state, space_id: null });
  expect(from("/argos/today")).toBeNull();
  history.replaceState(null, "", "/");
  stop();
});
