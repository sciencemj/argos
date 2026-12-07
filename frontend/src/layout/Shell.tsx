import { useEffect, useState } from "react";
import { Outlet, useLocation, useNavigate } from "react-router";
import { useSpaces } from "../api";
import { CommandBar, setCommandBar, useCommandShortcut } from "../commandBar";
import { onMainNavigate } from "../desktop";
import { MenuIcon, PanelLeftIcon } from "../icons";
import { useRealtimeStatus } from "../realtime";
import { btn } from "../ui";
import { Sidebar } from "./Sidebar";

const COLLAPSED_KEY = "argos.sidebarCollapsed";

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

/** Sidebar folded away on desktop, remembered per device; ⌘\ (Ctrl+\) toggles. */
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
  // biome-ignore lint/correctness/useExhaustiveDependencies: toggle only uses the setter
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "\\") {
        event.preventDefault();
        toggle();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return [collapsed, toggle];
}

/** What the phone header names: the page or the space. */
function usePageTitle(pathname: string): string {
  const { data: spaces = [] } = useSpaces();
  if (pathname.startsWith("/s/")) {
    const space = spaces.find((s) => s.id === pathname.split("/")[2]);
    return space ? `# ${space.name}` : "스페이스";
  }
  const titles: [string, string][] = [
    ["/today", "오늘"],
    ["/settings", "설정"],
    ["/activity", "활동/프로세스"],
    ["/approvals", "승인 대기"],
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
  if (status === "open" || !late) return null;
  return (
    <div
      role="status"
      className="pointer-events-none fixed top-3 left-1/2 z-50 -translate-x-1/2 rounded-full border border-line bg-card px-4 py-1.5 text-[12.5px] whitespace-nowrap text-text-2 shadow-lift max-md:top-[calc(56px+env(safe-area-inset-top))]"
    >
      실시간 연결이 끊겼어요 · 다시 연결하는 중…
    </div>
  );
}

/** Sidebar 224px (foldable) · main. Phones (≤767px): top bar and the sidebar in a drawer. */
export function Shell() {
  const { pathname } = useLocation();
  const [drawer, setDrawer] = useState(false);
  const [collapsed, toggleCollapsed] = useCollapsed();
  const title = usePageTitle(pathname);
  useCommandShortcut();
  const navigate = useNavigate();
  // biome-ignore lint/correctness/useExhaustiveDependencies: subscribe once
  useEffect(() => onMainNavigate((path) => navigate(path)), []);
  // biome-ignore lint/correctness/useExhaustiveDependencies: close on navigation
  useEffect(() => setDrawer(false), [pathname]);

  return (
    <div
      className={`grid h-full grid-rows-[minmax(0,1fr)] bg-page max-md:grid-cols-[minmax(0,1fr)] max-md:grid-rows-[auto_minmax(0,1fr)] ${
        collapsed
          ? "grid-cols-[minmax(0,1fr)]"
          : "grid-cols-[224px_minmax(0,1fr)]"
      }`}
    >
      {!collapsed && (
        <div className="min-h-0 max-md:hidden">
          <Sidebar onCollapse={toggleCollapsed} />
        </div>
      )}
      <header className="hidden items-center gap-2 border-b border-line-soft bg-sidebar px-4 pt-[env(safe-area-inset-top)] max-md:flex max-md:h-[calc(48px+env(safe-area-inset-top))]">
        <button
          type="button"
          className={btn.icon}
          aria-label="메뉴 열기"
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
          검색·명령
        </button>
      </header>
      <main className="relative min-h-0 overflow-y-auto pb-[env(safe-area-inset-bottom)]">
        {collapsed && (
          <button
            type="button"
            aria-label="사이드바 펼치기"
            title="사이드바 펼치기 (⌘\)"
            onClick={toggleCollapsed}
            className="fixed top-3 left-3 z-20 inline-flex size-9 cursor-pointer items-center justify-center rounded-full border border-line-soft bg-card text-text-3 shadow-raised hover:text-ink max-md:hidden"
          >
            <PanelLeftIcon />
          </button>
        )}
        <div key={pathname} className="view-in h-full">
          <Outlet />
        </div>
      </main>
      <ConnectionBanner />
      <CommandBar />
      {drawer && (
        <div className="fixed inset-0 z-40 md:hidden">
          <button
            type="button"
            aria-label="메뉴 닫기"
            className="absolute inset-0 bg-black/30"
            onClick={() => setDrawer(false)}
          />
          <div
            role="dialog"
            aria-label="메뉴"
            className="drawer-in absolute inset-y-0 left-0 w-[264px] max-w-[85vw] bg-sidebar pt-[env(safe-area-inset-top)] shadow-lift"
          >
            <Sidebar />
          </div>
        </div>
      )}
    </div>
  );
}
