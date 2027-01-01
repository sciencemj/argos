import {
  act,
  cleanup,
  fireEvent,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Bot } from "../api";
import { handleBrowser, showBrowser } from "../browserStore";
import { runningJob, spaces } from "../fixtures";
import { renderApp, stubApi, stubDesktop } from "../test-utils";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

const at = "2026-12-06T00:00:00+00:00";
const bot: Bot = {
  id: "b1",
  name: "paper",
  display_name: "논문 도우미",
  avatar: null,
  system_prompt: "",
  provider_id: null,
  model: null,
  permission_mode: null,
  created_at: at,
  updated_at: at,
};

const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [runningJob],
  "GET /api/v1/approvals": [],
  "GET /api/v1/bots": [bot],
  "GET /api/v1/health": { status: "ok", version: "0.4.0.dev0" },
};

test("one sidebar holds navigation, spaces, bots and settings; / goes to /today", async () => {
  stubApi(base);
  const { router } = renderApp("/");
  expect(router.state.location.pathname).toBe("/today");

  // The 68px rail and the always-on status bar are gone.
  expect(screen.queryByRole("navigation", { name: "영역" })).toBeNull();
  expect(screen.queryByText(/작업 \d개 실행 중/)).toBeNull();

  const sidebar = screen.getByRole("navigation", { name: "사이드바" });
  expect(within(sidebar).getByRole("link", { name: "오늘" })).toHaveAttribute(
    "href",
    "/today",
  );
  expect(
    within(sidebar).getByRole("link", { name: /활동/ }),
  ).toBeInTheDocument();
  expect(within(sidebar).getByText("승인 대기")).toBeInTheDocument();
  // System spaces open from 오늘; the others are listed with the add button.
  expect(
    await within(sidebar).findByRole("link", { name: /알고리즘/ }),
  ).toHaveAttribute("href", "/s/s-algo");
  expect(within(sidebar).queryByRole("link", { name: /# today/ })).toBeNull();
  expect(
    within(sidebar).getByRole("button", { name: "스페이스 추가" }),
  ).toBeInTheDocument();
  expect(within(sidebar).getByRole("link", { name: "설정" })).toHaveAttribute(
    "href",
    "/settings",
  );

  // A bot opens the chat with it; the pencil edits it.
  fireEvent.click(await within(sidebar).findByText("논문 도우미"));
  expect(router.state.location.search).toBe("?bot=b1");
  fireEvent.click(
    within(sidebar).getByRole("button", { name: "@paper 고치기" }),
  );
  expect(
    await screen.findByRole("dialog", { name: "봇 고치기" }),
  ).toBeInTheDocument();
});

test("the sidebar folds away (button or ⌘\\) and remembers it", async () => {
  stubApi(base);
  renderApp("/today");
  const slot = screen.getByTestId("sidebar-slot");
  expect(slot).not.toHaveAttribute("inert");
  fireEvent.click(screen.getByRole("button", { name: "사이드바 접기" }));
  expect(screen.queryByRole("navigation", { name: "사이드바" })).toBeNull();
  expect(localStorage.getItem("argos.sidebarCollapsed")).toBe("1");
  // Still mounted so the width can animate, but unreachable by Tab or a screen reader.
  expect(slot).toHaveAttribute("inert");
  expect(slot).toHaveAttribute("aria-hidden", "true");
  expect(slot).toHaveClass("w-0", "motion-reduce:transition-none");

  fireEvent.click(screen.getByRole("button", { name: "사이드바 펼치기" }));
  expect(
    screen.getByRole("navigation", { name: "사이드바" }),
  ).toBeInTheDocument();

  fireEvent.keyDown(window, { key: "\\", metaKey: true });
  expect(screen.queryByRole("navigation", { name: "사이드바" })).toBeNull();
  fireEvent.keyDown(window, { key: "\\", ctrlKey: true });
  expect(
    screen.getByRole("navigation", { name: "사이드바" }),
  ).toBeInTheDocument();
  expect(localStorage.getItem("argos.sidebarCollapsed")).toBe("0");
});

test("a folded sidebar stays folded on the next visit", () => {
  localStorage.setItem("argos.sidebarCollapsed", "1");
  stubApi(base);
  renderApp("/today");
  expect(screen.queryByRole("navigation", { name: "사이드바" })).toBeNull();
  expect(
    screen.getByRole("button", { name: "사이드바 펼치기" }),
  ).toBeInTheDocument();
});

test("space route shows the space; the phone header names it", async () => {
  stubApi({
    ...base,
    "GET /api/v1/tasks": [],
    "GET /api/v1/events": [],
  });
  renderApp("/s/s-algo?tab=tasks");
  expect(
    await screen.findByRole("heading", { name: "# 알고리즘" }),
  ).toBeInTheDocument();
  expect(within(screen.getByRole("banner")).getByText("# 알고리즘"));
  expect(screen.getByRole("tab", { name: "할 일" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(await screen.findByText("아직 할 일이 없어요.")).toBeInTheDocument();
});

test("space settings rename, make private and delete a space", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/runs": [],
    "PATCH /api/v1/spaces/s-algo": async (r: Request) => ({
      ...spaces[2],
      ...(await r.clone().json()),
    }),
    "DELETE /api/v1/spaces/s-algo": () => new Response(null, { status: 204 }),
  });
  const { router } = renderApp("/s/s-algo");
  fireEvent.click(await screen.findByRole("button", { name: "스페이스 설정" }));
  const dialog = await screen.findByRole("dialog", { name: "스페이스 설정" });
  const save = within(dialog).getByRole("button", { name: "저장" });
  expect(save).toBeDisabled();
  fireEvent.change(within(dialog).getByRole("textbox"), {
    target: { value: "알고리즘 2" },
  });
  fireEvent.click(
    within(dialog).getByRole("checkbox", { name: /비공개 · 클라우드 안 씀/ }),
  );
  fireEvent.click(save);
  await vi.waitFor(async () => {
    const patched = requests.find((r) => r.method === "PATCH");
    expect(await patched?.clone().json()).toEqual({
      name: "알고리즘 2",
      private: true,
    });
  });

  // Saving closes the dialog; open it again to delete.
  await vi.waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "스페이스 설정" })).toBeNull(),
  );
  fireEvent.click(screen.getByRole("button", { name: "스페이스 설정" }));
  const again = await screen.findByRole("dialog", { name: "스페이스 설정" });
  fireEvent.click(
    within(again).getByRole("button", { name: "스페이스 지우기" }),
  );
  const confirm = await screen.findByRole("dialog", {
    name: "스페이스를 지울까요?",
  });
  fireEvent.click(within(confirm).getByRole("button", { name: "지우기" }));
  await vi.waitFor(() => expect(router.state.location.pathname).toBe("/today"));
  expect(requests.some((r) => r.method === "DELETE")).toBe(true);
});

test("a new space can start private", async () => {
  const requests = stubApi({
    ...base,
    "POST /api/v1/spaces": async (r: Request) =>
      Response.json(
        { ...spaces[2], id: "s-new", ...(await r.clone().json()) },
        { status: 201 },
      ),
  });
  renderApp("/today");
  fireEvent.click(screen.getByRole("button", { name: "스페이스 추가" }));
  const dialog = await screen.findByRole("dialog", { name: "스페이스 추가" });
  fireEvent.change(within(dialog).getByPlaceholderText(/알고리즘/), {
    target: { value: "일기" },
  });
  fireEvent.click(within(dialog).getByRole("checkbox"));
  fireEvent.click(within(dialog).getByRole("button", { name: "추가하기" }));
  await vi.waitFor(async () => {
    const posted = requests.find((r) => r.method === "POST");
    expect(await posted?.clone().json()).toEqual({
      name: "일기",
      slug: "일기",
      private: true,
    });
  });
});

test("the phone drawer slides in and out and is inert while closed", () => {
  stubApi(base);
  renderApp("/today");
  const drawer = screen.getByTestId("drawer");
  expect(drawer).toHaveAttribute("inert");
  expect(screen.queryByRole("dialog", { name: "메뉴" })).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "메뉴 열기" }));
  expect(drawer).not.toHaveAttribute("inert");
  const panel = screen.getByRole("dialog", { name: "메뉴" });
  expect(panel).toHaveClass("translate-x-0");

  fireEvent.click(screen.getByRole("button", { name: "메뉴 닫기" }));
  // Kept mounted with the off-screen class so the slide-out can play.
  expect(panel).toBeInTheDocument();
  expect(panel).toHaveClass("-translate-x-full");
  expect(drawer).toHaveAttribute("inert");
});

test("browser pages leave dragging and zoom to the browser", () => {
  stubApi(base);
  renderApp("/settings");
  expect(document.querySelector("[data-tauri-drag-region]")).toBeNull();
  expect(fireEvent.keyDown(window, { key: "-", metaKey: true })).toBe(true);
});

test("desktop title bar follows native zoom and fullscreen while the sidebar folds", async () => {
  let fullscreen = false;
  const setZoom = vi.fn(async () => {});
  stubDesktop({
    window: {
      getCurrentWindow: () => ({ isFullscreen: async () => fullscreen }),
    },
    webview: { getCurrentWebview: () => ({ setZoom }) },
  });
  stubApi(base);
  localStorage.setItem("argos.zoom", "0.75");
  renderApp("/settings");
  const bar = document.querySelector('[data-tauri-drag-region="true"]');
  await vi.waitFor(() => expect(bar).toHaveStyle({ height: "59px" }));
  // The sidebar paints itself up to the window's top by the same height.
  expect(bar?.parentElement?.style.getPropertyValue("--titlebar")).toBe("59px");
  expect(
    document.querySelector('[data-testid="sidebar-slot"] > .to-window-top'),
  ).not.toBeNull();
  const fold = screen.getByRole("button", { name: "사이드바 접기" });
  expect(fold).not.toHaveAttribute("data-tauri-drag-region");
  expect(fold.parentElement).toHaveAttribute("data-tauri-drag-region", "deep");
  expect(
    screen.getByRole("button", { name: "메뉴 열기" }).parentElement,
  ).toHaveAttribute("data-tauri-drag-region", "deep");
  fireEvent.click(fold);
  expect(screen.getByRole("main")).toHaveAttribute("data-folded");
  expect(
    screen.getByRole("heading", { level: 1 }).parentElement,
  ).toHaveAttribute("data-tauri-drag-region", "deep");
  fireEvent.keyDown(window, { key: "0", metaKey: true });
  await vi.waitFor(() => expect(bar).toHaveStyle({ height: "44px" }));
  for (let i = 0; i < 12; i++)
    fireEvent.keyDown(window, { key: "+", metaKey: true });
  expect(setZoom).toHaveBeenLastCalledWith(2);
  await vi.waitFor(() => expect(bar).toHaveStyle({ height: "22px" }));
  fullscreen = true;
  fireEvent.resize(window);
  await vi.waitFor(() => expect(bar).toHaveStyle({ height: "0px" }));
  fullscreen = false;
  fireEvent.resize(window);
  await vi.waitFor(() => expect(bar).toHaveStyle({ height: "22px" }));
});

test("the menu bar's items act once, and it knows what is on screen", async () => {
  const setZoom = vi.fn(async () => {});
  const { tell, invoked, heard } = stubDesktop({
    webview: { getCurrentWebview: () => ({ setZoom }) },
  });
  stubApi(base);
  const { router } = renderApp("/activity");
  const slot = screen.getByTestId("sidebar-slot");
  // No browser yet: its item is off.
  expect(invoked.at(-1)).toEqual([
    "menu_state",
    { sidebar: true, browser: null },
  ]);
  tell("argos:command", "sidebar");
  expect(slot).toHaveAttribute("inert");
  expect(invoked.at(-1)?.[1]).toEqual({ sidebar: false, browser: null });

  act(() =>
    handleBrowser({
      type: "state",
      open: false,
      url: "",
      title: "",
      action: "",
      installed: true,
      installing: false,
      controlled: false,
      run_id: null,
      space_id: null,
      height: 700,
      can_back: false,
      can_forward: false,
      loading: false,
      problem: "",
    }),
  );
  tell("argos:command", "browser");
  expect(invoked.at(-1)?.[1]).toEqual({ sidebar: false, browser: true });
  act(() => showBrowser(false));

  tell("argos:command", "search");
  expect(screen.getByRole("combobox")).toBeInTheDocument();
  tell("argos:navigate", "/review"); // and the command bar makes way
  expect(router.state.location.pathname).toBe("/review");
  expect(screen.queryByRole("combobox")).toBeNull();

  tell("argos:command", "zoom-in");
  expect(setZoom).toHaveBeenLastCalledWith(1.1);
  tell("argos:command", "zoom-out");
  tell("argos:command", "zoom-out");
  expect(setZoom).toHaveBeenLastCalledWith(0.9);
  tell("argos:command", "zoom-reset");
  expect(setZoom).toHaveBeenLastCalledWith(1);
  expect(setZoom).toHaveBeenCalledTimes(4);

  // A key the page used goes no further, so the menu's item does not act on it too.
  for (const key of ["\\", "k", "=", "-", "0"])
    expect(fireEvent.keyDown(window, { key, metaKey: true })).toBe(false);

  cleanup();
  await vi.waitFor(() =>
    expect([...heard.values()].every((handlers) => !handlers.size)).toBe(true),
  );
});

test("in a narrow window the sidebar item opens and closes the drawer", () => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(width < 48rem)",
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  const { tell, invoked } = stubDesktop();
  stubApi(base);
  renderApp("/activity");
  const drawer = screen.getByTestId("drawer");
  expect(invoked.at(-1)?.[1]).toMatchObject({ sidebar: false });
  tell("argos:command", "sidebar");
  expect(drawer).not.toHaveAttribute("inert");
  expect(invoked.at(-1)?.[1]).toMatchObject({ sidebar: true });
  fireEvent.keyDown(window, { key: "\\", metaKey: true });
  expect(drawer).toHaveAttribute("inert");
  expect(localStorage.getItem("argos.sidebarCollapsed")).toBeNull();
});

test("desktop setup has a draggable header", async () => {
  vi.stubGlobal("__TAURI__", {});
  stubApi({ ...base, "GET /api/v1/setup": { done: false, legacy: null } });
  renderApp("/setup");
  expect(
    (await screen.findByRole("progressbar")).parentElement,
  ).toHaveAttribute("data-tauri-drag-region", "deep");
});

test("quick window has its own grip outside the input and no traffic light inset", () => {
  vi.stubGlobal("__TAURI__", {});
  stubApi(base);
  renderApp("/quick");
  expect(screen.getByTitle("창 이동")).toHaveAttribute(
    "data-tauri-drag-region",
    "deep",
  );
  expect(
    screen.getByRole("combobox").closest("[data-tauri-drag-region]"),
  ).toBeNull();
  expect(document.querySelector('[data-tauri-drag-region="true"]')).toBeNull();
});
