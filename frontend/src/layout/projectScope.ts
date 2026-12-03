import { useSyncExternalStore } from "react";

/** "영역을 바꿔도 모든 프로젝트 표시": the sidebar keeps every area's projects when an
 * area is picked on the rail (courses still follow the area). Kept per device. */
const KEY = "argos.allProjects";

function read(): boolean {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

let current = read();
const listeners = new Set<() => void>();

export function setAllProjects(on: boolean) {
  current = on;
  try {
    if (on) localStorage.setItem(KEY, "1");
    else localStorage.removeItem(KEY);
  } catch {
    // Storage can be unavailable (private mode); the choice still holds for this visit.
  }
  for (const l of listeners) l();
}

export function useAllProjects(): boolean {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
  );
}
