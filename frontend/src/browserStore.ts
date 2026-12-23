import { useSyncExternalStore } from "react";
import { basePath } from "./api";
import type { components } from "./api-types";

export type BrowserState = components["schemas"]["BrowserOut"];

interface View {
  state: BrowserState | null;
  frame: string | null;
  /** Where the agent last pressed; `n` restarts the ripple. */
  pointer: { x: number; y: number; n: number } | null;
  shown: boolean;
}

let view: View = { state: null, frame: null, pointer: null, shown: false };
const listeners = new Set<() => void>();
let socket: WebSocket | undefined;

function set(patch: Partial<View>) {
  view = { ...view, ...patch };
  for (const listener of listeners) listener();
}

export const useBrowser = () =>
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => view,
  );

export const showBrowser = (shown: boolean) => set({ shown });

export function handleBrowser(
  message:
    | ({ type: "state" } & BrowserState)
    | { type: "frame"; data: string }
    | { type: "pointer"; x: number; y: number },
) {
  if (message.type === "frame") set({ frame: message.data });
  else if (message.type === "pointer")
    set({
      pointer: {
        x: message.x,
        y: message.y,
        n: (view.pointer?.n ?? 0) + 1,
      },
    });
  else {
    const { type: _, ...state } = message;
    // It comes up by itself when the agent starts browsing.
    const started = state.open && !view.state?.open;
    set({
      state,
      shown: view.shown || started,
      ...(state.open ? {} : { frame: null, pointer: null }),
    });
  }
}

export const sendBrowser = (message: Record<string, unknown>) => {
  if (socket?.readyState === WebSocket.OPEN)
    socket.send(JSON.stringify(message));
};

export function connectBrowser(): () => void {
  let stopped = false;
  let retry: ReturnType<typeof setTimeout> | undefined;
  const open = () => {
    const url = new URL(`${basePath}/ws/browser`, location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(url);
    socket.onmessage = (event) => handleBrowser(JSON.parse(event.data));
    socket.onclose = () => {
      if (!stopped) retry = setTimeout(open, 3000);
    };
  };
  open();
  return () => {
    stopped = true;
    clearTimeout(retry);
    socket?.close();
  };
}
