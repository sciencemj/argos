import { useEffect, useState } from "react";
import { Outlet, useLocation, useNavigate } from "react-router";
import { CommandBar, setCommandBar, useCommandShortcut } from "../commandBar";
import { onMainNavigate } from "../desktop";
import { MenuIcon } from "../icons";
import { btn } from "../ui";
import { Rail } from "./Rail";
import { Sidebar } from "./Sidebar";
import { StatusBar } from "./StatusBar";

/** Rail 68px · sidebar 256px · main, over a 32px status bar. Phones (≤767px): top bar
 * and the rail + sidebar in a drawer. */
export function Shell() {
  const { pathname } = useLocation();
  const [drawer, setDrawer] = useState(false);
  useCommandShortcut();
  const navigate = useNavigate();
  // biome-ignore lint/correctness/useExhaustiveDependencies: subscribe once
  useEffect(() => onMainNavigate((path) => navigate(path)), []);
  // biome-ignore lint/correctness/useExhaustiveDependencies: close on navigation
  useEffect(() => setDrawer(false), [pathname]);

  return (
    <div className="grid h-full grid-cols-[68px_256px_minmax(0,1fr)] grid-rows-[minmax(0,1fr)_32px] bg-page max-md:grid-cols-[minmax(0,1fr)] max-md:grid-rows-[auto_minmax(0,1fr)]">
      <div className="contents max-md:hidden">
        <Rail />
        <Sidebar />
      </div>
      <header className="hidden items-center gap-2 border-b border-line-soft bg-sidebar px-4 pt-[env(safe-area-inset-top)] max-md:flex max-md:h-[calc(48px+env(safe-area-inset-top))]">
        <button
          type="button"
          className={btn.icon}
          aria-label="메뉴 열기"
          onClick={() => setDrawer(true)}
        >
          <MenuIcon />
        </button>
        <span className="text-[15px] font-medium text-ink">Argos</span>
        <button
          type="button"
          className={`${btn.ghost} ml-auto`}
          onClick={() => setCommandBar(true)}
        >
          검색·명령
        </button>
      </header>
      <main className="min-h-0 overflow-y-auto pb-[env(safe-area-inset-bottom)]">
        <div key={pathname} className="view-in h-full">
          <Outlet />
        </div>
      </main>
      <StatusBar className="col-span-3 max-md:hidden" />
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
            className="drawer-in absolute inset-y-0 left-0 grid w-[324px] max-w-[88vw] grid-cols-[68px_minmax(0,1fr)] bg-sidebar pt-[env(safe-area-inset-top)] shadow-lift"
          >
            <Rail />
            <Sidebar />
          </div>
        </div>
      )}
    </div>
  );
}
