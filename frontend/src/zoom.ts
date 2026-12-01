/** Interface zoom: ⌘= / ⌘- / ⌘0 (Ctrl on Windows and Linux), 75–150% in 10% steps,
 * remembered per device. The desktop app zooms its web view natively (like a browser's
 * page zoom); a browser tab gets CSS `zoom` on the root so the setting is the same
 * everywhere. index.html applies the saved level before first paint. */

export const ZOOM_KEY = "argos.zoom";
export const MIN_ZOOM = 0.75;
export const MAX_ZOOM = 1.5;
export const ZOOM_STEP = 0.1;

export type ZoomAction = "in" | "out" | "reset";

export function clampZoom(value: number): number {
  if (!Number.isFinite(value)) return 1;
  const clamped = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
  return Math.round(clamped * 100) / 100; // 1.1 stays 1.1, not 1.1000000000000001
}

export function nextZoom(current: number, action: ZoomAction): number {
  if (action === "reset") return 1;
  return clampZoom(current + (action === "in" ? ZOOM_STEP : -ZOOM_STEP));
}

export function readZoom(): number {
  try {
    const saved = localStorage.getItem(ZOOM_KEY);
    return saved === null ? 1 : clampZoom(Number(saved));
  } catch {
    return 1; // private window or blocked storage
  }
}

function saveZoom(value: number) {
  try {
    if (value === 1) localStorage.removeItem(ZOOM_KEY);
    else localStorage.setItem(ZOOM_KEY, String(value));
  } catch {
    // applies for this visit only
  }
}

const isMac = () =>
  /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

/** Which zoom a key press asks for, if any: ⌘ on macOS, Ctrl elsewhere; the main row
 * (=, +, -, 0, also with Shift for +) and the number pad. */
export function zoomShortcut(
  event: Pick<KeyboardEvent, "key" | "code" | "metaKey" | "ctrlKey" | "altKey">,
  mac: boolean = isMac(),
): ZoomAction | null {
  const mod = mac
    ? event.metaKey && !event.ctrlKey
    : event.ctrlKey && !event.metaKey;
  if (!mod || event.altKey) return null;
  const { key, code } = event;
  if (key === "=" || key === "+" || code === "Equal" || code === "NumpadAdd")
    return "in";
  if (
    key === "-" ||
    key === "_" ||
    code === "Minus" ||
    code === "NumpadSubtract"
  )
    return "out";
  if (key === "0" || code === "Digit0" || code === "Numpad0") return "reset";
  return null;
}

type TauriWebview = { setZoom: (value: number) => Promise<void> };

function desktopWebview(): TauriWebview | undefined {
  const tauri = (
    window as unknown as {
      __TAURI__?: { webview?: { getCurrentWebview?: () => TauriWebview } };
    }
  ).__TAURI__;
  return tauri?.webview?.getCurrentWebview?.();
}

/** Shows `value` without saving it. */
export function applyZoom(value: number) {
  const webview = desktopWebview();
  if (webview) {
    document.documentElement.style.removeProperty("zoom");
    void webview.setZoom(value).catch(() => undefined);
    return;
  }
  if (value === 1) document.documentElement.style.removeProperty("zoom");
  else document.documentElement.style.setProperty("zoom", String(value));
}

let current = 1;

export const currentZoom = () => current;

export function setZoom(value: number) {
  current = clampZoom(value);
  saveZoom(current);
  applyZoom(current);
}

/** Boot: the saved level, and the shortcuts for the whole page (capture phase, so an
 * input or editor that handles ⌘= itself never sees it). Returns the cleanup. */
export function installZoom(): () => void {
  current = readZoom();
  applyZoom(current);
  const onKey = (event: KeyboardEvent) => {
    const action = zoomShortcut(event);
    if (action === null) return;
    event.preventDefault(); // not the browser's own page zoom as well
    setZoom(nextZoom(current, action));
  };
  window.addEventListener("keydown", onKey, { capture: true });
  return () => window.removeEventListener("keydown", onKey, { capture: true });
}
