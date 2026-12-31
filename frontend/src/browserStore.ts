import { useEffect, useSyncExternalStore } from "react";
import { basePath } from "./api";
import type { components } from "./api-types";

export type BrowserState = components["schemas"]["BrowserOut"];

interface View {
  state: BrowserState | null;
  /** `size`: the number of the page's size it was taken at; a click on it says so. */
  frame: { data: string; size: number } | null;
  /** Where the agent last pressed, at which size; `n` restarts the ripple. */
  pointer: { x: number; y: number; size: number; n: number } | null;
  shown: boolean;
  /** Connections made so far: a server that started again has forgotten the panel's size. */
  connections: number;
}

let view: View = {
  state: null,
  frame: null,
  pointer: null,
  shown: false,
  connections: 0,
};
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

/** As it is now, outside of rendering. */
export const readBrowser = () => view;

export const showBrowser = (shown: boolean) => set({ shown });

export function handleBrowser(
  message:
    | ({ type: "state" } & BrowserState)
    | { type: "frame"; data: string; size: number }
    | { type: "pointer"; x: number; y: number; size: number },
) {
  if (message.type === "frame")
    set({ frame: { data: message.data, size: message.size } });
  else if (message.type === "pointer")
    set({
      pointer: {
        x: message.x,
        y: message.y,
        size: message.size,
        n: (view.pointer?.n ?? 0) + 1,
      },
    });
  else {
    const { type: _, ...state } = message;
    // The big panel never opens by itself: the chat shows it small until asked.
    set({
      state,
      ...(state.open ? {} : { frame: null }),
      // A page of another height is laid out anew: nothing is where it was pressed.
      ...(state.open && state.height === view.state?.height
        ? {}
        : { pointer: null }),
    });
  }
}

let here: string | undefined;
/** The space whose page is on screen (BrowserPanel keeps it): where the user's hand leads
 * the browser belongs to it. */
export const setBrowserSpace = (id?: string) => {
  here = id;
};
/** Outside the spaces, the one whose conversation opened the page; else nobody's. */
const currentSpace = () => here ?? view.state?.space_id ?? null;

export const sendBrowser = (message: Record<string, unknown>) => {
  if (socket?.readyState === WebSocket.OPEN)
    socket.send(JSON.stringify({ ...message, space_id: currentSpace() }));
};

/** What shows the picture on this screen now. */
const pictures = { panel: 0, laptop: 0 };
let told = "";
/** Tells the server whether the picture can be seen here (it makes none for nobody), and
 * whether the panel is open: then it keeps a page longer. */
function look() {
  const { panel, laptop } = pictures;
  const now = {
    picture: panel + laptop > 0 && document.visibilityState === "visible",
    panel: panel > 0,
  };
  const news = JSON.stringify(now);
  if (news === told) return;
  told = news;
  sendBrowser({ type: "look", ...now });
}

/** For what shows the picture, while it does (`on`). */
export function useLook(where: keyof typeof pictures, on = true) {
  useEffect(() => {
    if (!on) return;
    pictures[where] += 1;
    queueMicrotask(look); // after both, when the panel takes the laptop's place
    return () => {
      pictures[where] -= 1;
      queueMicrotask(look);
    };
  }, [where, on]);
}

export function connectBrowser(): () => void {
  let stopped = false;
  let retry: ReturnType<typeof setTimeout> | undefined;
  const open = () => {
    const url = new URL(`${basePath}/ws/browser`, location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(url);
    socket.onopen = () => {
      told = ""; // it knows nothing yet
      look();
      set({ connections: view.connections + 1 });
    };
    socket.onmessage = (event) => handleBrowser(JSON.parse(event.data));
    socket.onclose = () => {
      if (!stopped) retry = setTimeout(open, 3000);
    };
  };
  open();
  document.addEventListener("visibilitychange", look);
  return () => {
    stopped = true;
    document.removeEventListener("visibilitychange", look);
    clearTimeout(retry);
    socket?.close();
  };
}
