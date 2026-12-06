import type { QueryClient } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import { basePath, invalidateFor, keys } from "./api";

export type RealtimeStatus = "connecting" | "open" | "closed";

type Message =
  | { type: `object.${string}`; object_type: string }
  | { type: "job.updated" };

let status: RealtimeStatus = "connecting";
const listeners = new Set<() => void>();

function setStatus(next: RealtimeStatus) {
  status = next;
  for (const listener of listeners) listener();
}

export function useRealtimeStatus(): RealtimeStatus {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => status,
  );
}

export function handleMessage(queryClient: QueryClient, message: Message) {
  if (message.type === "job.updated")
    queryClient.invalidateQueries({ queryKey: keys.jobs });
  else if ("object_type" in message)
    invalidateFor(queryClient, message.object_type);
}

/** One /ws connection for the app; reconnects with backoff and refetches everything
 * whenever it (re)connects. Returns a stop function. */
export function connectRealtime(queryClient: QueryClient): () => void {
  let socket: WebSocket | undefined;
  let retry = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;

  const open = () => {
    const url = new URL(`${basePath}/ws`, location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    setStatus("connecting");
    socket = new WebSocket(url);
    socket.onopen = () => {
      // Refetch on every open, the first too: writes between the first HTTP loads and
      // this connection (or during a gap) sent events nobody heard. A load still in
      // flight from before the socket may predate those writes: cancel it, then refetch.
      queryClient.invalidateQueries({ refetchType: "none" });
      void queryClient
        .cancelQueries()
        .then(() => queryClient.refetchQueries({ type: "active" }));
      retry = 0;
      setStatus("open");
    };
    socket.onmessage = (event) => {
      handleMessage(queryClient, JSON.parse(event.data as string) as Message);
    };
    socket.onclose = () => {
      setStatus("closed");
      if (stopped) return;
      timer = setTimeout(open, Math.min(30_000, 1000 * 2 ** retry));
      retry += 1;
    };
  };

  open();
  return () => {
    stopped = true;
    clearTimeout(timer);
    socket?.close();
  };
}
