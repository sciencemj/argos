import { useSyncExternalStore } from "react";

// Reply text streaming in for runs that have not saved their message yet, by run id.
const texts = new Map<string, string>();
/** What a run is doing now (backend `RunState`), since when. */
export type RunState = { name: string; tool?: string | null; since: number };
const states = new Map<string, RunState>();
const listeners = new Set<() => void>();

function changed() {
  for (const listener of listeners) listener();
}

export function appendToken(runId: string, text: string) {
  texts.set(runId, (texts.get(runId) ?? "") + text);
  changed();
}

/** All of a run's text so far, after some of it was taken back. */
export function setStreamText(runId: string, text: string) {
  texts.set(runId, text);
  changed();
}

export function setRunState(runId: string, name: string, tool?: string | null) {
  states.set(runId, { name, tool, since: Date.now() });
  changed();
}

/** Drops a run's streamed text and state once its saved message (or error) is shown. */
export function clearStream(runId: string) {
  const had = texts.delete(runId);
  if (states.delete(runId) || had) changed();
}

/** Forgets what every run was doing: after a gap in the connection it may have moved on.
 * The next `agent.state` says it again. */
export function clearRunStates() {
  if (states.size === 0) return;
  states.clear();
  changed();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useRunState(runId: string): RunState | undefined {
  return useSyncExternalStore(subscribe, () => states.get(runId));
}

export function useStreamText(runId: string): string {
  return useSyncExternalStore(subscribe, () => texts.get(runId) ?? "");
}
