/** Bridge to the desktop app (desktop/src-tauri). The Tauri shell exposes a few commands
 * to pages served from its own server; in a browser there is no bridge and these no-op. */
type Tauri = {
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

/** The app asks an already open main window to go to a path (lib.rs show_main): routing
 * in the page instead of reloading keeps what lives only in memory. */
export function onMainNavigate(cb: (path: string) => void) {
  void tauri()
    ?.event?.listen("argos:navigate", (event) => {
      if (typeof event.payload === "string") cb(event.payload);
    })
    .catch(() => undefined);
}
