import { useEffect, useRef, useState, useSyncExternalStore } from "react";

type Toast = {
  text: string;
  /** Shows 되돌리기; it runs instead of `commit`. */
  undo?: () => void;
  /** Runs once when the toast leaves without 되돌리기: time is up, another toast takes
   * its place, or the page closes. For writes that wait for the user's second thought. */
  commit?: () => void;
};

const UNDO_MS = 5000;
const NOTE_MS = 2600;

let current: Toast | null = null;
const listeners = new Set<() => void>();

function set(next: Toast | null) {
  current = next;
  for (const listener of listeners) listener();
}

function settle(toast: Toast | null) {
  if (!toast || toast !== current) return;
  set(null);
  toast.commit?.();
}

export function showToast(toast: Toast) {
  settle(current);
  set(toast);
}

/** One notice at a time, above everything: what just happened, and a way back. */
export function Toaster() {
  const toast = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => current,
  );
  const [held, setHeld] = useState(false); // pointer or focus on it: time stops
  // The last text stays while the toast fades out.
  const last = useRef<Toast | null>(null);
  if (toast) last.current = toast;
  useEffect(() => {
    if (!toast || held) return;
    const timer = setTimeout(
      () => settle(toast),
      toast.undo ? UNDO_MS : NOTE_MS,
    );
    return () => clearTimeout(timer);
  }, [toast, held]);
  useEffect(() => {
    const leave = () => settle(current);
    window.addEventListener("pagehide", leave);
    return () => window.removeEventListener("pagehide", leave);
  }, []);
  const shown = toast ?? last.current;
  return (
    <div
      role="status"
      hidden={!toast}
      onMouseEnter={() => setHeld(true)}
      onMouseLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={() => setHeld(false)}
      className="toast-motion fixed bottom-[calc(var(--dock,0px)+24px)] left-[calc(50%+var(--side,0px)/2)] max-md:left-1/2 z-50 [--toast-from:8px] flex max-w-[calc(100vw-32px)] -translate-x-1/2 items-center gap-4 rounded-xl bg-step-5 px-4 py-2.5 text-[13.5px] text-on-dark shadow-lift"
    >
      <span className="min-w-0 truncate">{shown?.text}</span>
      {shown?.undo && (
        <button
          type="button"
          className="shrink-0 cursor-pointer font-semibold underline underline-offset-[3px]"
          onClick={() => {
            setHeld(false);
            const undo = toast?.undo;
            set(null);
            undo?.();
          }}
        >
          되돌리기
        </button>
      )}
    </div>
  );
}
