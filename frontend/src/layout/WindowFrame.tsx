import { type CSSProperties, useEffect, useState } from "react";
import { Outlet } from "react-router";
import { inDesktopApp, watchTitleBar } from "../desktop";

export function WindowFrame() {
  const [height, setHeight] = useState(44);
  useEffect(() => {
    if (inDesktopApp()) return watchTitleBar(setHeight);
  }, []);
  if (!inDesktopApp()) return <Outlet />;
  return (
    <div
      // What reaches up beside the window buttons (`.to-window-top`) needs its height.
      style={{ "--titlebar": `${height}px` } as CSSProperties}
      className="canvas flex h-full flex-col bg-page"
    >
      <div
        aria-hidden="true"
        data-tauri-drag-region="true"
        className="shrink-0"
        style={{ height }}
      />
      {/* Anchor fixed controls, drawers and dialogs below the native title bar too. */}
      <div className="min-h-0 flex-1 [contain:layout]">
        <Outlet />
      </div>
    </div>
  );
}
