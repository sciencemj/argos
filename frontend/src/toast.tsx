import {
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { t } from "./i18n";
import { CloseIcon } from "./icons";
import { reach } from "./ui";

type Toast = {
  text: string;
  /** A line under the text that wraps instead of being cut (a link's address). */
  detail?: ReactNode;
  /** Choices: the toast then waits for one (or 닫기, Esc) and takes the focus meanwhile. */
  actions?: { label: string; run: () => void }[];
  /** With `actions`, for advice nobody asked for: it leaves the focus where it is, waits
   * for another toast to end, and comes back after one. Runs when it is closed. */
  onClose?: () => void;
  /** Shows 되돌리기; it runs instead of `commit`. */
  undo?: () => void;
  /** Runs once when the toast leaves without 되돌리기: time is up, another toast takes
   * its place, or the page closes. For writes that wait for the user's second thought. */
  commit?: () => void;
};

const UNDO_MS = 5000;
const NOTE_MS = 2600;

let current: Toast | null = null;
let waiting: Toast | null = null; // advice (`onClose`) that another toast covers
const listeners = new Set<() => void>();

function set(next: Toast | null) {
  if (next && current?.onClose) waiting = current;
  current = next ?? waiting;
  if (!next) waiting = null;
  for (const listener of listeners) listener();
}

function settle(toast: Toast | null) {
  if (!toast || toast !== current) return;
  set(null);
  toast.commit?.();
}

export function showToast(toast: Toast) {
  if (toast.onClose && current) {
    waiting = toast;
    return;
  }
  if (!current?.onClose) settle(current);
  set(toast);
}

/** Where ⌘Z takes back typing. A checkbox or a button is no such place. */
const editable = (el: EventTarget | null) =>
  el instanceof Element &&
  el.closest(
    "textarea, [contenteditable]:not([contenteditable=false]), input:not([type=checkbox], [type=radio], [type=button], [type=submit], [type=range])",
  ) !== null;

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
  const box = useRef<HTMLDivElement>(null);
  const before = useRef<HTMLElement | null>(null); // where the focus goes back to
  const textId = useId();
  const detailId = useId();
  const waits = Boolean(toast?.actions?.length);
  useEffect(() => {
    if (!toast?.actions?.length || toast.onClose) return;
    if (!box.current?.contains(document.activeElement))
      before.current = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLElement>("[data-choice]")?.focus();
  }, [toast]);
  const close = (run?: () => void) => {
    setHeld(false);
    set(null);
    before.current?.focus();
    before.current = null;
    run?.();
  };
  useEffect(() => {
    if (!toast || held || toast.actions?.length) return;
    const timer = setTimeout(
      () => settle(toast),
      toast.undo ? UNDO_MS : NOTE_MS,
    );
    return () => clearTimeout(timer);
  }, [toast, held]);
  useEffect(() => {
    const leave = () => {
      waiting = null;
      settle(current);
    };
    window.addEventListener("pagehide", leave);
    return () => window.removeEventListener("pagehide", leave);
  }, []);
  const undoable = Boolean(toast?.undo);
  const takeBack = () => {
    setHeld(false);
    const undo = current?.undo;
    set(null);
    undo?.();
  };
  // biome-ignore lint/correctness/useExhaustiveDependencies: takeBack reads the live toast
  useEffect(() => {
    if (!undoable) return;
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey) return;
      // A Korean layout can report "ㅋ": then its place on the keyboard counts.
      const key = e.key > "~" ? e.code : e.key;
      if (!/^(key)?z$/i.test(key)) return;
      if (e.defaultPrevented || editable(e.target)) return;
      e.preventDefault();
      takeBack();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [undoable]);
  const shown = toast ?? last.current;
  const dismiss = () => close(toast?.onClose);
  return (
    <div
      ref={box}
      role="status"
      aria-live={waits && !toast?.onClose ? "off" : undefined} // the dialog inside is read when it takes focus
      hidden={!toast}
      onMouseEnter={() => setHeld(true)}
      onMouseLeave={() => setHeld(false)}
      onFocus={(e) => {
        setHeld(true);
        // Advice took no focus when it came: it goes back to where the user left from.
        if (toast?.onClose && !e.currentTarget.contains(e.relatedTarget))
          before.current = e.relatedTarget as HTMLElement | null;
      }}
      onBlur={() => setHeld(false)}
      className={`toast-motion glass toast fixed bottom-[calc(var(--dock,0px)+24px)] left-[calc(50%+var(--side,0px)/2)] max-md:left-1/2 z-50 [--toast-from:8px] flex max-w-[calc(100vw-32px)] -translate-x-1/2 items-center gap-4 ${shown?.actions?.length ? "w-[32rem]" : ""} rounded-xl bg-step-5 [--focus:var(--on-dark)] px-4 py-2.5 text-[13.5px] text-on-dark shadow-lift`}
    >
      {shown?.actions?.length ? (
        <div
          role="dialog"
          aria-labelledby={textId}
          aria-describedby={shown.detail ? detailId : undefined}
          className="flex min-w-0 flex-1 flex-col gap-2"
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.stopPropagation();
              dismiss();
            }
          }}
        >
          <div className="flex items-start gap-3">
            <span id={textId} className="min-w-0 flex-1">
              {shown.text}
            </span>
            <button
              type="button"
              aria-label={t("닫기", "Close")}
              title={t("닫기", "Close")}
              className="-m-1 inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-on-dark/75 hover:text-on-dark"
              onClick={dismiss}
            >
              <CloseIcon size={14} />
            </button>
          </div>
          {shown.detail && (
            <div
              id={detailId}
              className="max-h-32 overflow-y-auto font-mono text-[12px] break-all select-text"
            >
              {shown.detail}
            </div>
          )}
          <div className="flex flex-wrap justify-end gap-3">
            {shown.actions.map((a) => (
              <button
                key={a.label}
                data-choice
                type="button"
                className={`${reach} shrink-0 cursor-pointer font-semibold underline underline-offset-[3px]`}
                onClick={() => close(a.run)}
              >
                {a.label}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <span className="min-w-0 truncate">{shown?.text}</span>
      )}
      {shown?.undo && (
        <button
          type="button"
          className={`${reach} shrink-0 cursor-pointer font-semibold underline underline-offset-[3px]`}
          title={t("되돌리기 (⌘Z)", "Undo (⌘Z)")}
          onClick={takeBack}
        >
          {t("되돌리기", "Undo")}
        </button>
      )}
    </div>
  );
}
