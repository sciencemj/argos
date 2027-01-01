import {
  type CSSProperties,
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type WheelEvent,
} from "react";
import {
  matchPath,
  Navigate,
  Outlet,
  useLocation,
  useNavigate,
} from "react-router";
import { useSetup, useSpaces } from "../api";
import {
  BrowserPanel,
  BrowserSwitch,
  toggleBrowser,
  useBrowserShortcut,
} from "../browserPanel";
import { readBrowser, useBrowser } from "../browserStore";
import { newConversation } from "../chat";
import { CommandBar, setCommandBar, useCommandShortcut } from "../commandBar";
import {
  dragRegion,
  onMainNavigate,
  onMenuCommand,
  reportMenu,
} from "../desktop";
import { t } from "../i18n";
import { MenuIcon, PanelLeftIcon } from "../icons";
import { useRealtimeStatus } from "../realtime";
import { Toaster } from "../toast";
import { btn, Overlay } from "../ui";
import { Sidebar } from "./Sidebar";

const COLLAPSED_KEY = "argos.sidebarCollapsed";

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

/** Sidebar folded away on desktop, remembered per device. */
function useCollapsed(): [boolean, () => void] {
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const toggle = () =>
    setCollapsed((was) => {
      try {
        localStorage.setItem(COLLAPSED_KEY, was ? "0" : "1");
      } catch {
        // private mode: the choice lasts this session only
      }
      return !was;
    });
  return [collapsed, toggle];
}

// Tailwind's `max-md`: the sidebar is in the drawer.
const narrow = () =>
  typeof matchMedia === "function" ? matchMedia("(width < 48rem)") : undefined;

const useNarrow = () =>
  useSyncExternalStore(
    (listener) => {
      const query = narrow();
      query?.addEventListener("change", listener);
      return () => query?.removeEventListener("change", listener);
    },
    () => narrow()?.matches ?? false,
  );

/** The menu bar of the Mac app, and ⌘\ (Ctrl+\) for the sidebar in a browser too. */
function useCommands(sidebar: boolean, toggleSidebar: () => void) {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  const { data: spaces } = useSpaces();
  const { state, shown } = useBrowser();
  const browser = state ? shown : null;
  useEffect(() => void reportMenu(sidebar, browser), [sidebar, browser]);

  const startConversation = () => {
    const open = matchPath("/s/:spaceId", pathname)?.params.spaceId;
    const space = open ?? spaces?.find((s) => s.kind === "system")?.id;
    const chat = open ? `/s/${open}` : "/today";
    // On the chat already, a draft beside it stays open.
    if (pathname !== chat || new URLSearchParams(search).has("tab"))
      navigate(chat);
    if (space) newConversation(space);
  };
  const run = (command: string) => {
    if (command === "search") return setCommandBar(true);
    if (command === "sidebar") return toggleSidebar();
    if (command === "browser") return toggleBrowser(!readBrowser().shown, true);
    if (command === "new-chat") {
      setCommandBar(false);
      startConversation();
    }
  };
  const latest = useRef({ run, navigate });
  latest.current = { run, navigate };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.altKey) return; // the browser panel's
      if ((event.metaKey || event.ctrlKey) && event.key === "\\") {
        event.preventDefault();
        latest.current.run("sidebar");
      }
    };
    window.addEventListener("keydown", onKey);
    const stopCommands = onMenuCommand((command) =>
      latest.current.run(command),
    );
    const stopNavigate = onMainNavigate((path) => {
      setCommandBar(false);
      latest.current.navigate(path);
    });
    return () => {
      window.removeEventListener("keydown", onKey);
      stopCommands();
      stopNavigate();
    };
  }, []);
}

/** What the phone header names: the page or the space. */
function usePageTitle(pathname: string): string {
  const { data: spaces = [] } = useSpaces();
  if (pathname.startsWith("/s/")) {
    const space = spaces.find((s) => s.id === pathname.split("/")[2]);
    return space ? `# ${space.name}` : t("스페이스", "Space");
  }
  const titles: [string, string][] = [
    ["/today", t("오늘", "Today")],
    ["/settings", t("설정", "Settings")],
    ["/activity", t("활동", "Activity")],
    ["/approvals", t("승인 대기", "Approvals")],
    ["/review", t("주간 회고", "Weekly review")],
  ];
  return titles.find(([path]) => pathname.startsWith(path))?.[1] ?? "Argos";
}

/** Shown only while the live connection is down (after a short grace, so a normal
 * page load never flashes it). */
function ConnectionBanner() {
  const status = useRealtimeStatus();
  const [late, setLate] = useState(false);
  useEffect(() => {
    if (status === "open") return setLate(false);
    const timer = setTimeout(() => setLate(true), 2000);
    return () => clearTimeout(timer);
  }, [status]);
  return (
    <div
      role="status"
      hidden={status === "open" || !late}
      className="toast-motion glass pointer-events-none fixed top-3 left-1/2 z-50 -translate-x-1/2 rounded-full border border-line bg-card px-4 py-1.5 text-[12px] whitespace-nowrap text-text-2 shadow-lift max-md:top-[calc(56px+env(safe-area-inset-top))]"
    >
      {t(
        "실시간 연결이 끊겼어요 · 다시 연결하는 중…",
        "Live connection lost · Reconnecting…",
      )}
    </div>
  );
}

/** Sidebar 224px (foldable) · main. Phones (≤767px): top bar and the sidebar in a drawer. */
/** A page: its scroller, and the layer above it for what does not scroll. */
function Page() {
  const [layer] = useState(() => {
    const el = document.createElement("div");
    el.className = "page-layer pointer-events-none absolute inset-0";
    return el;
  });
  const attach = useCallback(
    (el: HTMLElement | null) => el?.append(layer),
    [layer],
  );
  // The wheel over the composer still scrolls the conversation behind it.
  const onWheel = (event: WheelEvent<HTMLElement>) => {
    if (event.ctrlKey || !layer.contains(event.target as Node)) return;
    for (
      let el = event.target as Element | null;
      el && el !== layer;
      el = el.parentElement
    )
      if (
        el.scrollHeight > el.clientHeight &&
        /auto|scroll/.test(getComputedStyle(el).overflowY)
      )
        return; // a long text or list scrolls itself
    event.currentTarget.scrollBy(0, event.deltaY);
  };
  return (
    <Overlay value={layer}>
      <div ref={attach} className="view-in h-full">
        <div
          data-scroller
          onWheel={onWheel}
          className="relative h-full overflow-y-auto overscroll-contain pb-[env(safe-area-inset-bottom)]"
        >
          <Outlet />
        </div>
      </div>
    </Overlay>
  );
}

/** One of the buttons that stand in for the folded sidebar. */
const folded =
  "inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-text-3 hover:bg-inset hover:text-ink";

export function Shell() {
  const { pathname } = useLocation();
  const [drawer, setDrawer] = useState(false);
  const [collapsed, toggleCollapsed] = useCollapsed();
  const title = usePageTitle(pathname);
  const { data: setup } = useSetup();
  useCommandShortcut();
  useBrowserShortcut();
  const inDrawer = useNarrow();
  useCommands(inDrawer ? drawer : !collapsed, () =>
    inDrawer ? setDrawer(!drawer) : toggleCollapsed(),
  );
  const { shown } = useBrowser();
  // biome-ignore lint/correctness/useExhaustiveDependencies: close on navigation, and for the browser it opened
  useEffect(() => setDrawer(false), [pathname, shown]);

  // A first run (or the first start of 0.4) begins with the setup.
  if (setup?.done === false) return <Navigate to="/setup" replace />;

  return (
    <div
      // Where the main column starts, so a toast centers on it.
      style={{ "--side": collapsed ? "0px" : "224px" } as CSSProperties}
      className="canvas grid h-full grid-cols-[auto_minmax(0,1fr)_auto] grid-rows-[minmax(0,1fr)] bg-page max-md:grid-cols-[minmax(0,1fr)] max-md:grid-rows-[auto_minmax(0,1fr)]"
    >
      {/* Width animates; the inner column stays 224px so labels never rewrap mid-slide. */}
      <div
        data-testid="sidebar-slot"
        aria-hidden={collapsed}
        inert={collapsed}
        className={`side-slot min-h-0 overflow-x-clip transition-[width] duration-200 ease-out motion-reduce:transition-none max-md:hidden ${
          collapsed ? "w-0" : "w-[224px]"
        }`}
      >
        <div
          className={`to-window-top glass glass-under relative h-full w-[224px] before:border-r transition-[translate,opacity] duration-200 ease-out motion-reduce:transition-none ${
            collapsed ? "-translate-x-6 opacity-0" : "translate-x-0 opacity-100"
          }`}
        >
          <Sidebar onCollapse={toggleCollapsed} />
        </div>
      </div>
      <header
        data-tauri-drag-region={dragRegion()}
        className="phone-bar glass to-window-top relative hidden items-center gap-2 border-b border-line-soft bg-sidebar px-4 pt-[env(safe-area-inset-top)] max-md:flex max-md:h-[calc(48px+env(safe-area-inset-top))]"
      >
        <button
          type="button"
          className={btn.icon}
          aria-label={t("메뉴 열기", "Open menu")}
          onClick={() => setDrawer(true)}
        >
          <MenuIcon />
        </button>
        <span className="min-w-0 truncate text-[15px] font-medium text-ink">
          {title}
        </span>
        <button
          type="button"
          className={`${btn.ghost} ml-auto`}
          onClick={() => setCommandBar(true)}
        >
          {t("검색·명령", "Search or command")}
        </button>
        <BrowserSwitch className={() => `${btn.icon} -mr-2`} />
      </header>
      <main
        data-folded={collapsed || undefined}
        className="relative min-h-0 overflow-hidden"
      >
        {collapsed && (
          <div className="glass fixed top-3 left-3 z-30 flex rounded-full border border-line-soft bg-card p-px shadow-raised max-md:hidden">
            <button
              type="button"
              aria-label={t("사이드바 펼치기", "Show sidebar")}
              title={t("사이드바 펼치기 (⌘\\)", "Show sidebar (⌘\\)")}
              onClick={toggleCollapsed}
              className={folded}
            >
              <PanelLeftIcon />
            </button>
            <BrowserSwitch
              className={(shown) =>
                `${folded} ${shown ? "bg-inset text-ink" : ""}`
              }
            />
          </div>
        )}
        {/* A new scroller for each page, so none opens where the last one was scrolled to. */}
        <Page key={pathname} />
      </main>
      <BrowserPanel />
      <ConnectionBanner />
      <Toaster />
      <CommandBar />
      {/* Stays mounted so it can slide out; hidden and inert while closed. */}
      <div
        data-testid="drawer"
        aria-hidden={!drawer}
        inert={!drawer}
        className={`fixed inset-0 z-40 transition-[visibility] duration-200 motion-reduce:transition-none md:hidden ${
          drawer ? "visible" : "invisible"
        }`}
      >
        <button
          type="button"
          aria-label={t("메뉴 닫기", "Close menu")}
          className={`absolute inset-0 bg-black/30 transition-opacity duration-200 motion-reduce:transition-none ${
            drawer ? "opacity-100" : "opacity-0"
          }`}
          onClick={() => setDrawer(false)}
        />
        <div
          role="dialog"
          aria-label={t("메뉴", "Menu")}
          className={`drawer glass absolute inset-y-0 left-0 w-[264px] max-w-[85vw] bg-sidebar pt-[env(safe-area-inset-top)] shadow-lift transition-transform duration-200 ease-out motion-reduce:transition-none ${
            drawer ? "translate-x-0" : "-translate-x-full"
          }`}
        >
          <Sidebar />
        </div>
      </div>
    </div>
  );
}
