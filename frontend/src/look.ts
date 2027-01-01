import { useSyncExternalStore } from "react";

/** The material of the app: "glass" is glass.css, switched by <html data-look>. */
export type Look = "default" | "glass";

const KEY = "argos.look";

function readLook(): Look {
  try {
    return localStorage.getItem(KEY) === "glass" ? "glass" : "default";
  } catch {
    return "default";
  }
}

let current = readLook();
const listeners = new Set<() => void>();

/** Mirrors the inline script in index.html. The default look leaves no trace. */
export function setLook(look: Look) {
  current = look;
  const root = document.documentElement;
  // In one step, like the theme (theme.ts).
  root.classList.add("theme-switch");
  if (look === "glass") root.dataset.look = look;
  else delete root.dataset.look;
  void root.offsetHeight;
  root.classList.remove("theme-switch");
  try {
    if (look === "glass") localStorage.setItem(KEY, look);
    else localStorage.removeItem(KEY);
  } catch {
    // Storage can be unavailable (private mode); the look still applies for this visit.
  }
  for (const l of listeners) l();
}

/** The saved look; re-renders when any control changes it. */
export function useLookPref(): Look {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
  );
}
