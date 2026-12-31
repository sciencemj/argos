import type { QueryClient } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import {
  appendToken,
  clearRunStates,
  clearStream,
  setRunState,
  setStreamText,
} from "./agentStream";
import {
  advisePool,
  basePath,
  invalidateFor,
  type Job,
  keys,
  modelQueries,
} from "./api";
import { followLanguage } from "./i18n";

export type RealtimeStatus = "connecting" | "open" | "closed";

type Message =
  | { type: `object.${string}`; object_type: string; object_id?: string }
  | { type: "job.updated"; job?: Partial<Job> & { kind?: string } }
  | { type: "agent.token" | "agent.text"; run_id: string; text: string }
  | { type: "agent.state"; run_id: string; state: string; tool?: string | null }
  | {
      type: "agent.step" | "agent.status" | "agent.done" | "agent.error";
      run_id: string;
    }
  | { type: "budget.downgraded" }
  | { type: "mlx.memory_short" }
  | { type: "connector.updated"; key: string }
  | { type: "automation.ran"; rule_id: string };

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

// A burst of writes (indexing a folder, a run's steps) refetches each query once.
const BATCH_MS = 100;
const queued = new WeakMap<QueryClient, Set<string>>();

function flush(queryClient: QueryClient) {
  const types = queued.get(queryClient);
  if (!types) return;
  queued.delete(queryClient);
  invalidateFor(queryClient, ...types);
}

function invalidateSoon(queryClient: QueryClient, objectType: string) {
  let types = queued.get(queryClient);
  if (!types) {
    types = new Set();
    queued.set(queryClient, types);
    setTimeout(() => flush(queryClient), BATCH_MS);
  }
  types.add(objectType);
}

export function handleMessage(queryClient: QueryClient, message: Message) {
  switch (message.type) {
    case "job.updated": {
      const job = message.job;
      const jobs = queryClient.getQueryData<Job[]>(keys.jobs);
      // Progress of a job already listed: patched in place, no refetch (a download
      // sends it up to twice a second).
      if (
        job?.id &&
        job.status === "running" &&
        jobs?.some((j) => j.id === job.id)
      ) {
        queryClient.setQueryData<Job[]>(keys.jobs, (list) =>
          list?.map((j) => (j.id === job.id ? { ...j, ...job } : j)),
        );
        return;
      }
      queryClient.invalidateQueries({ queryKey: keys.jobs });
      // A model download or a move of the models folder started or ended: Settings.
      if (job?.kind === "download" || job?.kind === "move")
        for (const queryKey of modelQueries)
          queryClient.invalidateQueries({ queryKey });
      if (job?.kind === "sync")
        queryClient.invalidateQueries({ queryKey: keys.connectors });
      if (job?.kind === "backup")
        queryClient.invalidateQueries({ queryKey: keys.backups });
      return;
    }
    case "connector.updated":
      queryClient.invalidateQueries({ queryKey: keys.connectors });
      return;
    case "automation.ran":
      queryClient.invalidateQueries({ queryKey: keys.automations });
      return;
    case "agent.token":
      appendToken(message.run_id, message.text);
      return;
    case "agent.text":
      setStreamText(message.run_id, message.text);
      return;
    case "agent.state":
      setRunState(message.run_id, message.state, message.tool);
      return;
    case "agent.done":
    case "agent.error":
      flush(queryClient); // the reply's own event must not wait behind this one
      // The saved reply (agent.done) arrives with its own object.created event.
      void queryClient
        .invalidateQueries({ queryKey: ["runs"] })
        .then(() => clearStream(message.run_id));
      queryClient.invalidateQueries({ queryKey: keys.usage });
      return;
    case "agent.step":
    case "agent.status":
      invalidateSoon(queryClient, "agent_run");
      return;
    case "mlx.memory_short":
      advisePool(queryClient);
      return;
    case "budget.downgraded":
      queryClient.invalidateQueries({ queryKey: keys.usage });
      return;
  }
  if ("object_type" in message) {
    // Also when an undo or another device changed it.
    if (
      message.object_type === "app_setting" &&
      message.object_id === "language"
    )
      void followLanguage();
    invalidateSoon(queryClient, message.object_type);
  }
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
      clearRunStates();
      // Refetch on every open, the first too: writes between the first HTTP loads and
      // this connection (or during a gap) sent events nobody heard. A load still in
      // flight from before the socket may predate those writes: cancel it, then refetch.
      queryClient.invalidateQueries({ refetchType: "none" });
      void queryClient
        .cancelQueries()
        .then(() => queryClient.refetchQueries({ type: "active" }));
      void followLanguage(); // no query, but as easily missed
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
