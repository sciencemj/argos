import { useSyncExternalStore } from "react";

/** The conversation open in a space: "new" until its first message is saved, "default"
 * for messages without a thread, else the id of its first message. */
const open = new Map<string, string>();
const listeners = new Set<() => void>();
const storageKey = (spaceId: string) => `argos.conversation.${spaceId}`;

/** sessionStorage: a reload keeps the place, opening the app again starts fresh. */
export function conversation(spaceId: string): string {
  let id = open.get(spaceId);
  if (id === undefined) {
    try {
      id = sessionStorage.getItem(storageKey(spaceId)) ?? "new";
    } catch {
      id = "new"; // storage is off: kept until the page reloads
    }
    open.set(spaceId, id);
  }
  return id;
}

export function setConversation(spaceId: string, id: string) {
  open.set(spaceId, id);
  try {
    sessionStorage.setItem(storageKey(spaceId), id);
  } catch {
    // storage is off
  }
  for (const listener of listeners) listener();
}

export const useConversation = (spaceId: string) =>
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => conversation(spaceId),
  );
