import { useSyncExternalStore } from "react";

/** The conversation open in a space: "new" until its first message is saved, "default"
 * for messages without a thread, else the id of its first message. */
type Open = {
  id: string;
  /** When it was opened (from the menu, a link, its first message): that is use too. */
  at: number;
};
const open = new Map<string, Open>();
const listeners = new Set<() => void>();
const storageKey = (spaceId: string) => `argos.conversation.${spaceId}`;

/** sessionStorage: a reload keeps the place, opening the app again starts fresh. */
function current(spaceId: string): Open {
  let now = open.get(spaceId);
  if (!now) {
    try {
      now = JSON.parse(sessionStorage.getItem(storageKey(spaceId)) ?? "null");
    } catch {
      // storage is off: kept until the page reloads
    }
    now ??= { id: "new", at: 0 };
    open.set(spaceId, now);
  }
  return now;
}

export const conversation = (spaceId: string) => current(spaceId).id;
export const openedAt = (spaceId: string) => current(spaceId).at;

export function setConversation(spaceId: string, id: string) {
  const now = { id, at: Date.now() };
  open.set(spaceId, now);
  try {
    sessionStorage.setItem(storageKey(spaceId), JSON.stringify(now));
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
