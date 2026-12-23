import { useSyncExternalStore } from "react";

// Reply text streaming in for runs that have not saved their message yet, by run id.
const texts = new Map<string, string>();
const listeners = new Set<() => void>();

function changed() {
  for (const listener of listeners) listener();
}

export function appendToken(runId: string, text: string) {
  texts.set(runId, (texts.get(runId) ?? "") + text);
  changed();
}

/** Drops a run's streamed text once its saved message (or error) is shown. */
export function clearStream(runId: string) {
  if (texts.delete(runId)) changed();
}

export function useStreamText(runId: string): string {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => texts.get(runId) ?? "",
  );
}
