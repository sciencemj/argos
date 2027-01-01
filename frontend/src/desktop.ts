/** Bridge to the desktop app (desktop/src-tauri). The Tauri shell exposes a few commands
 * to pages served from its own server; in a browser there is no bridge and these no-op. */
type Tauri = {
  window?: { getCurrentWindow(): { isFullscreen(): Promise<boolean> } };
  webview?: { getCurrentWebview(): { setZoom(value: number): Promise<void> } };
  core: {
    invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
  };
  event?: {
    listen: (
      event: string,
      handler: (event: { payload: unknown }) => void,
    ) => Promise<unknown>;
  };
};

const tauri = (): Tauri | undefined =>
  (window as unknown as { __TAURI__?: Tauri }).__TAURI__;

export const inDesktopApp = () => tauri() !== undefined;

function invoke(cmd: string, args?: Record<string, unknown>) {
  return tauri()
    ?.core.invoke(cmd, args)
    .catch(() => undefined);
}

/** Hides the quick command window (⌘⇧Space). */
export const hideQuickWindow = () => invoke("hide_quick");

/** Brings the main window forward at an app path. */
export const openMainWindow = (path: string) => invoke("open_main", { path });

/** Hears an event of the app, until the returned function is called. */
function listen(event: string, cb: (payload: string) => void) {
  let stopped = false;
  const unlisten = tauri()
    ?.event?.listen(event, ({ payload }) => {
      if (!stopped && typeof payload === "string") cb(payload);
    })
    .catch(() => undefined);
  return () => {
    stopped = true;
    void unlisten?.then((stop) => typeof stop === "function" && stop());
  };
}

/** The app asks an already open main window to go to a path (lib.rs show_main): routing
 * in the page instead of reloading keeps what lives only in memory. */
export const onMainNavigate = (cb: (path: string) => void) =>
  listen("argos:navigate", cb);

/** An item of the Mac's menu bar that the page carries out (its id in menu.rs). */
export const onMenuCommand = (cb: (command: string) => void) =>
  listen("argos:command", cb);

/** What is on screen, for the menu bar's show/hide titles; `browser` is null while there
 * is no browser to show. */
export const reportMenu = (sidebar: boolean, browser: boolean | null) =>
  invoke("menu_state", { sidebar, browser });

// Tauri's deep regions skip interactive descendants, including icons inside buttons.
export const dragRegion = () => (inDesktopApp() ? "deep" : undefined);

/** As far as the page shrinks and grows: text at twice its size, as Apple's accessibility
 * guideline asks. */
const ZOOM = [0.75, 2] as const;

/** The native traffic lights stay 20 to 34 points from the top of the window as the page zooms.
 * Reserve 44 points, even at minimum zoom. Keep the quick webview at its own size. */
export function watchTitleBar(change: (height: number) => void) {
  const main = tauri()?.window?.getCurrentWindow();
  const view = tauri()?.webview?.getCurrentWebview();
  let fullscreen = false;
  let zoom = 1;
  let requested = 1;
  let disposed = false;
  let revision = 0;
  function update() {
    if (!disposed) change(fullscreen ? 0 : Math.ceil(44 / zoom));
  }
  async function checkFullscreen() {
    if (!main) return;
    const id = ++revision;
    const active = await main.isFullscreen().catch(() => false);
    if (id !== revision) return;
    fullscreen = active;
    update();
  }
  let timer: number | undefined;
  function resize() {
    void checkFullscreen();
    // macOS can finish the native full-screen transition after the last resize.
    window.clearTimeout(timer);
    timer = window.setTimeout(checkFullscreen, 500);
  }
  async function apply(value: number) {
    if (!view) return;
    requested = Math.max(
      ZOOM[0],
      Math.min(ZOOM[1], Math.round(value * 100) / 100),
    );
    const next = requested;
    try {
      await view.setZoom(next);
    } catch {
      if (requested === next) requested = zoom;
      return;
    }
    if (disposed || requested !== next) return;
    zoom = next;
    update();
    try {
      localStorage.setItem("argos.zoom", String(zoom));
    } catch {
      // Storage may be disabled.
    }
  }
  function keydown(e: KeyboardEvent) {
    if (!view || !e.metaKey || e.altKey || e.ctrlKey) return;
    if (!["=", "+", "-", "0"].includes(e.key)) return;
    e.preventDefault(); // and so the menu bar's item does not act on it too
    void apply(e.key === "0" ? 1 : requested + (e.key === "-" ? -0.1 : 0.1));
  }
  const stopCommands = onMenuCommand((command) => {
    if (command === "zoom-in") void apply(requested + 0.1);
    else if (command === "zoom-out") void apply(requested - 0.1);
    else if (command === "zoom-reset") void apply(1);
  });
  try {
    const saved = Number(localStorage.getItem("argos.zoom"));
    if (saved >= ZOOM[0] && saved <= ZOOM[1]) void apply(saved);
  } catch {
    // Use native zoom.
  }
  void checkFullscreen();
  window.addEventListener("resize", resize);
  window.addEventListener("keydown", keydown, true);
  return () => {
    disposed = true;
    stopCommands();
    window.clearTimeout(timer);
    window.removeEventListener("resize", resize);
    window.removeEventListener("keydown", keydown, true);
  };
}

/** Opens an http(s) or mailto link in the default browser; the app checks it again. */
export const openExternal = (url: string) => invoke("open_external", { url });
