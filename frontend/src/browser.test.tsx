import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import {
  connectBrowser,
  handleBrowser,
  sendBrowser,
  showBrowser,
} from "./browserStore";
import { spaces } from "./fixtures";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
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
  can_back: true,
  can_forward: false,
  loading: false,
  problem: "",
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
    handleBrowser({ type: "frame", data: "Zm9v", size: 1 });
  });
  // Small in the conversation first; pressing it opens the panel.
  expect(panel()).not.toBeInTheDocument();
  fireEvent.click(
    await screen.findByRole("button", { name: "에이전트 브라우저 크게 보기" }),
  );
  expect(screen.getByRole("textbox", { name: "주소" })).toHaveValue(
    "https://example.com/",
  );
  expect(panel()).toHaveTextContent("누르는 중");
  expect(screen.getByRole("button", { name: "내가 하기" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "중지하고 닫기" }));
  await vi.waitFor(() => {
    const sent = requests.map((r) => `${r.method} ${new URL(r.url).pathname}`);
    expect(sent).toContain("POST /api/v1/runs/r1/cancel");
    expect(sent).toContain("DELETE /api/v1/browser");
  });
  act(() => handleBrowser({ ...state, controlled: true, action: "" }));
  expect(screen.getByRole("button", { name: "이어서 해" })).toBeInTheDocument();
  expect(panel()).toHaveTextContent("내가 조작하는 중");
  fireEvent.click(screen.getByRole("button", { name: "브라우저 접기" }));
  expect(panel()).not.toBeInTheDocument();
});

test("the agent's pointer moves to each press and hides while the user drives", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser(state);
    handleBrowser({ type: "frame", data: "Zm9v", size: 1 });
    handleBrowser({ type: "pointer", x: 100, y: 70, size: 1 });
  });
  const pointer = await screen.findByTestId("agent-pointer"); // on the small laptop
  expect(pointer).toHaveStyle({ left: "10%", top: "10%" });
  act(() => handleBrowser({ type: "pointer", x: 500, y: 350, size: 1 }));
  // The same element, so it moves there instead of appearing.
  expect(screen.getByTestId("agent-pointer")).toBe(pointer);
  expect(pointer).toHaveStyle({ left: "50%", top: "50%" });
  act(() => handleBrowser({ ...state, controlled: true, action: "" }));
  expect(screen.queryByTestId("agent-pointer")).not.toBeInTheDocument();
});

test.each([
  // the conversation's width, and what its text gives up
  [760, "240px"],
  [600, "240px"],
  [599, null],
])("the small laptop in a conversation of %ipx", async (talk, given) => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(talk);
  stubApi({ "GET /api/v1/spaces": spaces });
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => handleBrowser(state));
  const laptop = await screen.findByRole("button", { name: /크게 보기/ });
  const width = () =>
    document.documentElement.style.getPropertyValue("--laptop");
  expect(width()).toBe(given ?? "0px");
  // Beside the text it needs no room under the last message.
  expect(laptop.classList.contains("-left-px")).toBe(given === null);
  // It stands above the composer's box with a gap, whatever that holds.
  expect(laptop).toHaveClass("bottom-[calc(100%+12px)]");
  expect(laptop.parentElement).toHaveClass("desk");
  const under = document.querySelector("section[aria-label=대화] .h-36");
  expect(under !== null).toBe(given === null);
  act(() => handleBrowser({ ...state, open: false }));
  expect(width()).toBe("");
});

test("a press on a taller page lands where it was made", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser({ ...state, height: 1400 });
    handleBrowser({ type: "frame", data: "Zm9v", size: 2 });
    handleBrowser({ type: "pointer", x: 100, y: 1400, size: 2 });
  });
  const pointer = await screen.findByTestId("agent-pointer");
  expect(pointer).toHaveStyle({ left: "10%", top: "100%" });
  // The small laptop shows the part of the page around it: here its lower half.
  expect(pointer.parentElement).toHaveStyle({ translate: "0 -50%" });
  act(() => handleBrowser({ type: "frame", data: "Zm9v", size: 3 }));
  expect(screen.queryByTestId("agent-pointer")).not.toBeInTheDocument();
  act(() => handleBrowser({ type: "frame", data: "Zm9v", size: 2 }));
  expect(screen.getByTestId("agent-pointer")).toBeInTheDocument();
  act(() => handleBrowser({ ...state, height: 900 }));
  expect(screen.queryByTestId("agent-pointer")).not.toBeInTheDocument();
});

test("the panel opens without an agent, folds at the same place, and is told by its words", async () => {
  const sent: Record<string, unknown>[] = [];
  vi.stubGlobal(
    "WebSocket",
    class {
      static OPEN = 1;
      readyState = 1;
      send = (text: string) => sent.push(JSON.parse(text));
      close = () => {};
    },
  );
  const requests = stubApi({
    "GET /api/v1/spaces": spaces,
    "DELETE /api/v1/browser": {},
  });
  const stop = connectBrowser();
  renderApp("/activity");
  await screen.findByRole("button", { name: "검색·명령" });
  const empty = {
    ...state,
    open: false,
    url: "",
    title: "",
    action: "",
    run_id: null,
    space_id: null,
  };
  act(() => handleBrowser(empty));
  // In the sidebar's list, and in the phone's top bar.
  const [item, phones] = screen.getAllByRole("button", { name: "브라우저" });
  expect(item.previousElementSibling).toHaveTextContent("승인 대기");
  expect(item).toHaveAttribute(
    "title",
    expect.stringMatching(/^브라우저 열기 \(.+\)$/),
  );
  expect(phones).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(item); // no pointer: `detail` is 0
  // The page behind it stays the marked one.
  expect(screen.getByRole("link", { name: "활동/프로세스" })).toHaveClass(
    "bg-inset",
  );
  expect(item).not.toHaveClass("bg-inset");
  const fold = screen.getByRole("button", { name: "브라우저 접기" });
  expect(fold).toHaveFocus();
  expect(phones).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("textbox", { name: "주소" })).toBeInTheDocument();

  // A page the user opened: nobody works, so nothing is stopped.
  const mine = { ...state, action: "", run_id: null, controlled: true };
  act(() => handleBrowser(mine));
  expect(item.title).toMatch(/^브라우저 접기 .*열린 페이지가 있어요$/);
  const close = screen.getByRole("button", { name: "페이지 닫기" });
  expect(screen.queryByRole("button", { name: "중지하고 닫기" })).toBeNull();
  fireEvent.click(close);
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "DELETE")).toBe(true),
  );
  expect(requests.some((r) => r.url.endsWith("/cancel"))).toBe(false);

  sent.length = 0;
  fireEvent.click(fold);
  expect(screen.queryByRole("button", { name: "브라우저 접기" })).toBeNull();
  expect(item).toHaveFocus();
  // Out of sight it is not the user's any more: an agent may be asked about it.
  expect(sent).toMatchObject([{ type: "control", on: false }]);

  // While an agent waits for the user, folding hands nothing over.
  act(() => {
    handleBrowser({ ...state, controlled: true });
    showBrowser(true);
  });
  sent.length = 0;
  fireEvent.click(screen.getByRole("button", { name: "브라우저 접기" }));
  expect(sent).toEqual([]);

  // With the sidebar folded the focus goes to the switch that stands in for it.
  fireEvent.click(screen.getByRole("button", { name: "사이드바 접기" }));
  const unfold = screen.getByRole("button", { name: "사이드바 펼치기" });
  const beside = unfold.nextElementSibling as HTMLElement;
  fireEvent.click(beside);
  expect(beside).toHaveAttribute("aria-expanded", "true");
  phones.style.display = "none"; // as on a wide screen
  fireEvent.click(screen.getByRole("button", { name: "브라우저 접기" }));
  expect(beside).toHaveFocus();
  fireEvent.click(unfold);

  // On a phone the menu makes way for the browser opened from it.
  fireEvent.click(screen.getByRole("button", { name: "메뉴 열기" }));
  const menu = within(screen.getByRole("dialog", { name: "메뉴" }));
  fireEvent.click(menu.getByRole("button", { name: "브라우저" }));
  expect(screen.getByTestId("drawer")).toHaveAttribute("inert");
  act(() => {
    showBrowser(false);
    handleBrowser(empty);
  });
  localStorage.clear();
  stop();
});

test("the browser panel has a shortcut of its own and a line in the command bar", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  renderApp("/activity");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => handleBrowser(state));
  const panel = () => screen.queryByRole("button", { name: "브라우저 접기" });
  const keys = { key: "«", code: "Backslash", metaKey: true, altKey: true };
  fireEvent.keyDown(window, keys);
  expect(panel()).toBeInTheDocument();
  fireEvent.keyDown(window, keys);
  expect(panel()).toBeNull();
  fireEvent.keyDown(window, { key: "\\", code: "Backslash", metaKey: true });
  expect(panel()).toBeNull(); // the sidebar's
  localStorage.clear();
  fireEvent.keyDown(window, { key: "k", metaKey: true });
  fireEvent.click(await screen.findByRole("option", { name: /브라우저 열기/ }));
  expect(panel()).toBeInTheDocument();
  act(() => showBrowser(false));
});

test("a click says which picture it was made on", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  const sent: Record<string, unknown>[] = [];
  vi.stubGlobal(
    "WebSocket",
    class {
      static OPEN = 1;
      readyState = 1;
      send = (text: string) => sent.push(JSON.parse(text));
      close = () => {};
    },
  );
  const stop = connectBrowser();
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser({ ...state, open: false }); // no picture from before
    handleBrowser({ ...state, controlled: true, action: "" });
    showBrowser(true);
  });
  const page = await screen.findByRole("button", { name: "브라우저 화면" });
  page.getBoundingClientRect = () =>
    ({ left: 10, top: 20, width: 500, height: 350 }) as DOMRect;
  sent.length = 0;
  fireEvent.click(page, { clientX: 110, clientY: 120 });
  expect(sent).toEqual([]); // no picture yet
  act(() => handleBrowser({ type: "frame", data: "Zm9v", size: 4 }));
  // The page is taller already, the picture is still the one from before.
  act(() => handleBrowser({ ...state, controlled: true, height: 1000 }));
  fireEvent.click(page, { clientX: 110, clientY: 120 });
  fireEvent.wheel(page, { deltaY: 30 });
  expect(sent).toMatchObject([
    { type: "click", x: 200, y: 200, size: 4 },
    { type: "scroll", dy: 30, size: 4 },
  ]);
  act(() => showBrowser(false));
  stop();
});

test("the panel asks for its height when it changes, never because another did", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  const sent: Record<string, unknown>[] = [];
  let connected: (() => void) | undefined;
  vi.stubGlobal(
    "WebSocket",
    class {
      static OPEN = 1;
      readyState = 1;
      set onopen(tell: () => void) {
        connected = tell;
      }
      send = (text: string) => sent.push(JSON.parse(text));
      close = () => {};
    },
  );
  const observers: (() => void)[] = [];
  const laidOut = () => {
    for (const tell of observers) tell();
  };
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        observers.push(callback);
      }
      observe() {}
      disconnect() {}
    },
  );
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  let tall = 900;
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(1000);
  vi.spyOn(Element.prototype, "clientHeight", "get").mockImplementation(
    () => tall,
  );
  const heights = () =>
    sent.splice(0).flatMap((m) => (m.type === "size" ? [m.height] : []));
  const stop = connectBrowser();
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser(state);
    showBrowser(true);
  });
  act(() => laidOut());
  await vi.waitFor(() => expect(heights()).toEqual([900]));
  // Another device's panel has its own height: this one leaves it alone until it is used.
  act(() => handleBrowser({ ...state, height: 900 }));
  act(() => handleBrowser({ ...state, height: 1700 }));
  expect(heights()).toEqual([]);
  fireEvent.focus(window);
  expect(heights()).toEqual([900]);
  tall = 1200;
  act(() => laidOut());
  await vi.waitFor(() => expect(heights()).toEqual([1200]));
  // A server that started again does not know it.
  act(() => connected?.());
  expect(heights()).toEqual([1200]);
  act(() => showBrowser(false));
  stop();
  vi.restoreAllMocks();
});

test("the toolbar takes the browser first; an empty one starts with an address", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  const sent: Record<string, unknown>[] = [];
  vi.stubGlobal(
    "WebSocket",
    class {
      static OPEN = 1;
      readyState = 1;
      send = (text: string) => sent.push(JSON.parse(text));
      close = () => {};
    },
  );
  const stop = connectBrowser();
  const kinds = () => sent.splice(0).map((m) => m.on ?? m.url ?? m.type);
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser(state);
    showBrowser(true);
  });
  const back = await screen.findByRole("button", { name: "뒤로" });
  sent.length = 0;
  fireEvent.click(back);
  expect(kinds()).toEqual([true, "back"]);
  expect(screen.getByRole("button", { name: "앞으로" })).toBeDisabled();

  act(() => handleBrowser({ ...state, controlled: true, action: "" }));
  fireEvent.click(screen.getByRole("button", { name: "새로고침" }));
  expect(kinds()).toEqual(["reload"]); // already the user's
  fireEvent.keyDown(screen.getByLabelText(/브라우저에 입력/), { key: "F6" });
  expect(screen.getByRole("button", { name: "이어서 해" })).toHaveFocus();

  act(() => handleBrowser({ ...state, open: false, url: "", action: "" }));
  expect(screen.queryByRole("button", { name: "뒤로" })).toBeNull();
  const address = screen.getByRole("textbox", { name: "주소" });
  fireEvent.change(address, { target: { value: "naver.com" } });
  fireEvent.click(screen.getByRole("button", { name: "열기" }));
  expect(kinds()).toEqual([true, "naver.com"]);
  act(() => showBrowser(false));
  stop();
});

test("the panel's width is remembered and a double click resets it", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser(state);
    showBrowser(true);
  });
  const edge = await screen.findByRole("separator");
  fireEvent.keyDown(edge, { key: "ArrowLeft" }); // no layout here: the narrowest
  expect(localStorage.getItem("argos.browserWidth")).toBe("360");
  fireEvent.doubleClick(edge);
  expect(localStorage.getItem("argos.browserWidth")).toBeNull();
  act(() => showBrowser(false));
});

test("what the user does in the browser says which space they are in", async () => {
  const sent: unknown[] = [];
  class Socket {
    static OPEN = 1;
    readyState = 1;
    send = (text: string) => sent.push(JSON.parse(text));
    close = () => {};
  }
  vi.stubGlobal("WebSocket", Socket);
  stubApi({ "GET /api/v1/spaces": spaces });
  const stop = connectBrowser();
  const { router } = renderApp("/s/s-personal?tab=tasks");
  await screen.findByRole("button", { name: "검색·명령" });
  const from = async (path?: string) => {
    if (path) await act(() => router.navigate(path));
    sendBrowser({ type: "goto", url: "example.com" });
    return (sent.at(-1) as { space_id: unknown }).space_id;
  };
  act(() => handleBrowser({ ...state, space_id: "s-algo" }));
  expect(await from()).toBe("s-personal");
  await vi.waitFor(async () => expect(await from("/today")).toBe("s-today"));
  expect(await from("/activity")).toBe("s-algo"); // whose conversation opened it
  act(() => handleBrowser({ ...state, open: false, space_id: null }));
  expect(await from()).toBeNull(); // nobody's
  stop();
});

/** A textarea's events as an engine sends them: [type, the field's text now, extra]. */
type Typed = [string, string, Record<string, unknown>?];

test.each<[string, Typed[], unknown[]]>([
  [
    "Chrome: a syllable, the next one, Enter",
    [
      ["compositionStart", ""],
      ["input", "ㅎ"],
      ["input", "하"],
      ["keyDown", "하", { key: "Process", keyCode: 229, isComposing: true }],
      ["input", "하"],
      ["compositionEnd", "하"],
      ["compositionStart", ""],
      ["input", "ㄱ"],
      ["keyDown", "ㄱ", { key: "Enter", keyCode: 229, isComposing: true }],
      ["compositionEnd", "ㄱ"],
      ["keyDown", "", { key: "Enter", keyCode: 13 }],
    ],
    ["~ㅎ", "~하", "하", "~ㄱ", "ㄱ", "Enter"],
  ],
  [
    "Safari: each input before its key, the field emptied before the end",
    [
      ["compositionStart", ""],
      ["input", "ㅎ"],
      ["keyDown", "ㅎ", { key: "g", keyCode: 229, isComposing: true }],
      ["input", "ㅎ"],
      ["input", "하"],
      ["input", "", { inputType: "deleteCompositionText" }],
      ["input", "하", { inputType: "insertFromComposition" }],
      ["compositionEnd", "하"],
      ["keyDown", "", { key: "Enter", keyCode: 13 }],
    ],
    ["~ㅎ", "~하", "하", "Enter"],
  ],
  [
    "Safari: Backspace empties a syllable, the next one is for the page",
    [
      ["compositionStart", ""],
      ["input", "ㅎ"],
      ["input", "", { inputType: "deleteCompositionText" }],
      ["compositionEnd", ""],
      ["keyDown", "", { key: "Backspace", keyCode: 229 }],
      ["compositionEnd", ""],
      ["keyDown", "", { key: "Backspace", keyCode: 8 }],
    ],
    ["~ㅎ", "~", "Backspace"],
  ],
  [
    "Chrome: Backspace empties a syllable",
    [
      ["compositionStart", ""],
      ["input", "ㅎ"],
      ["input", ""],
      ["compositionEnd", ""],
    ],
    ["~ㅎ", "~"],
  ],
  [
    "Safari: Enter that only chooses a Japanese word",
    [
      ["compositionStart", ""],
      ["input", "か"],
      ["input", "蚊"],
      ["compositionEnd", "蚊"],
      ["keyDown", "", { key: "Enter", keyCode: 229 }],
    ],
    ["~か", "~蚊", "蚊"],
  ],
])("a syllable goes over as it grows. %s", async (_, typed, told) => {
  stubApi({ "GET /api/v1/spaces": spaces });
  const sent: Record<string, unknown>[] = [];
  vi.stubGlobal(
    "WebSocket",
    class {
      static OPEN = 1;
      readyState = 1;
      send = (text: string) => sent.push(JSON.parse(text));
      close = () => {};
    },
  );
  const stop = connectBrowser();
  renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  act(() => {
    handleBrowser({ ...state, controlled: true, action: "" });
    showBrowser(true);
  });
  const field =
    await screen.findByLabelText<HTMLTextAreaElement>(/브라우저에 입력/);
  const put = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype,
    "value",
  )?.set;
  sent.length = 0;
  for (const [type, text, extra] of typed) {
    put?.call(field, text);
    fireEvent[type as "input"](field, extra);
  }
  expect(
    sent.map((m) => (m.type === "compose" ? `~${m.text}` : (m.text ?? m.key))),
  ).toEqual(told);
  expect(field).toHaveValue("");
  act(() => showBrowser(false));
  stop();
});

test("the server hears whether the picture can be seen here", async () => {
  stubApi({ "GET /api/v1/spaces": spaces });
  const sent: Record<string, unknown>[] = [];
  let connected: (() => void) | undefined;
  vi.stubGlobal(
    "WebSocket",
    class {
      static OPEN = 1;
      readyState = 1;
      set onopen(tell: () => void) {
        connected = tell;
      }
      send = (text: string) => sent.push(JSON.parse(text));
      close = () => {};
    },
  );
  let window: DocumentVisibilityState = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => window);
  const looks = () =>
    sent
      .splice(0)
      .flatMap((m) => (m.type === "look" ? [[m.picture, m.panel]] : []));
  const stop = connectBrowser();
  const { router } = renderApp("/s/s-algo");
  await screen.findByRole("button", { name: "검색·명령" });
  await act(async () => handleBrowser({ ...state, open: false }));
  expect(looks()).toEqual([]);
  await act(async () => handleBrowser(state)); // the small laptop
  expect(looks()).toEqual([[true, false]]);
  await act(async () => showBrowser(true)); // the panel in its place, told once
  expect(looks()).toEqual([[true, true]]);
  window = "hidden";
  fireEvent(document, new Event("visibilitychange"));
  expect(looks()).toEqual([[false, true]]);
  act(() => connected?.()); // a new connection knows nothing yet
  expect(looks()).toEqual([[false, true]]);
  window = "visible";
  fireEvent(document, new Event("visibilitychange"));
  expect(looks()).toEqual([[true, true]]);
  await act(async () => router.navigate("/activity")); // the panel stays
  expect(looks()).toEqual([]);
  await act(async () => showBrowser(false));
  await vi.waitFor(() => expect(looks()).toEqual([[false, false]])); // once it has slid away
  await act(async () => router.navigate("/s/s-algo"));
  expect(looks()).toEqual([[true, false]]);
  await act(async () => handleBrowser({ ...state, open: false }));
  expect(looks()).toEqual([[false, false]]);
  stop();
});
