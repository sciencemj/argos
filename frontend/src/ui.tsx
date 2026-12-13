import {
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { CheckIcon, ChevronDownIcon } from "./icons";

// Shared class strings (docs/design-system.md 5): pill buttons, 24px cards, orange only
// on the one main action. Buttons never shrink or wrap ("내려받기" must not break).
export const btn = {
  cta: "inline-flex shrink-0 whitespace-nowrap h-9 items-center gap-1.5 rounded-full bg-cta px-[18px] text-[13.5px] font-medium text-on-cta shadow-raised cursor-pointer disabled:opacity-50",
  outline:
    "inline-flex shrink-0 whitespace-nowrap h-9 items-center gap-1.5 rounded-full border border-line bg-card px-4 text-[13.5px] font-medium text-text cursor-pointer disabled:opacity-50",
  ghost:
    "inline-flex shrink-0 whitespace-nowrap h-9 items-center gap-1.5 rounded-full px-2.5 text-[13.5px] text-text-3 cursor-pointer hover:text-ink disabled:opacity-50",
  icon: "inline-flex shrink-0 whitespace-nowrap size-8 items-center justify-center rounded-full text-text-3 cursor-pointer hover:bg-inset hover:text-ink",
  danger:
    "inline-flex shrink-0 whitespace-nowrap h-9 items-center gap-1.5 rounded-full border border-danger-line bg-danger-bg px-4 text-[13.5px] font-medium text-danger cursor-pointer disabled:opacity-50",
};

export const card = "rounded-3xl border border-line-soft bg-card shadow-sm";

/** Every floating menu (select, context menu, model picker, slash menu): one surface. */
export const popover = "rounded-2xl border border-line bg-card shadow-lift";

export const field =
  "h-10 w-full border-0 border-b border-line bg-transparent px-0.5 text-[14px] text-text outline-none placeholder:text-meta focus:border-ink";

export const label = "text-[11.5px] font-medium text-meta";

export function Chip({ children }: { children: ReactNode }) {
  return (
    <span className="rounded-full bg-inset px-[9px] py-0.5 text-[11.5px] font-medium whitespace-nowrap text-text-2">
      {children}
    </span>
  );
}

export function Skeleton({ compact = false }: { compact?: boolean }) {
  return (
    <span role="status" className="flex flex-col gap-4 py-1">
      <span className="sr-only">불러오는 중…</span>
      <span className="skeleton h-3 w-3/5 max-w-64 rounded-full" />
      {!compact && (
        <>
          <span className="skeleton h-3 w-4/5 max-w-96 rounded-full" />
          <span className="skeleton h-3 w-2/5 max-w-48 rounded-full" />
        </>
      )}
    </span>
  );
}

export function Count({ value }: { value: number }) {
  return (
    <span key={value} className="count-in inline-block tabular-nums">
      {value}
    </span>
  );
}

export function TaskCheck({
  title,
  checked,
  disabled,
  onChange,
}: {
  title: string;
  checked: boolean;
  disabled?: boolean;
  onChange: () => void;
}) {
  return (
    <span className="relative inline-flex size-4 shrink-0">
      <input
        type="checkbox"
        aria-label={`${title} 끝냄`}
        className="task-check size-full cursor-pointer appearance-none rounded-[5px] border border-hash bg-card checked:border-cta checked:bg-cta hover:border-text-2 forced-colors:appearance-auto"
        checked={checked}
        disabled={disabled}
        onChange={onChange}
      />
      <span className="task-tick pointer-events-none absolute inset-0 text-on-cta forced-colors:hidden">
        <CheckIcon />
      </span>
    </span>
  );
}

export function ErrorText({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="error-in m-0 text-[12.5px] text-danger">
      {error instanceof Error ? error.message : String(error)}
    </p>
  );
}

/** Native <dialog>: focus trap, Esc to close and backdrop come from the browser. */
export function Dialog({
  open,
  onClose,
  title,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      onClose={onClose}
      aria-label={title}
      className="m-auto w-[420px] max-w-[calc(100vw-32px)] rounded-3xl border border-line-soft bg-card p-6 text-text shadow-lift backdrop:bg-black/30"
    >
      <h2 className="m-0 mb-5 text-[22px] font-light tracking-[-0.02em] text-ink">
        {title}
      </h2>
      {children}
    </dialog>
  );
}

/** Empty state: one quiet line (docs/design-system.md 5.8). */
export function Empty({ children }: { children: ReactNode }) {
  return <p className="m-0 text-[13px] text-meta">{children}</p>;
}

const timeFormat = new Intl.DateTimeFormat("ko-KR", {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

/** Viewer's local time, e.g. "12. 6. 17:30". */
export function formatTime(iso: string): string {
  return timeFormat.format(new Date(iso));
}

const LOCALITY_LABEL = {
  device: "이 기기",
  lan: "내 네트워크",
  cloud: "클라우드",
} as const;

export type Locality = keyof typeof LOCALITY_LABEL;

export function localityLabel(locality: string): string {
  return LOCALITY_LABEL[locality as Locality] ?? locality;
}

/** Where a model runs. "클라우드" is a notice, not a danger: --warn, never rose. */
export function LocalityBadge({ locality }: { locality: string }) {
  return (
    <span
      className={`rounded-full bg-inset px-[9px] py-0.5 text-[11.5px] font-medium whitespace-nowrap ${
        locality === "cloud" ? "text-warn" : "text-text-2"
      }`}
    >
      {localityLabel(locality)}
    </span>
  );
}

export type Option<T extends string> = {
  value: T;
  label: string;
  hint?: string;
};

/** The themed select (docs/design-system.md 5.3): an underlined field that opens a
 * listbox popover. ↑↓ Home End Enter Space Esc. */
export function SelectMenu<T extends string>({
  value,
  options,
  onChange,
  label: name,
  placeholder = "선택",
  disabled,
  pill = false,
  up = false,
}: {
  value: T | undefined;
  options: Option<T>[];
  onChange: (value: T) => void;
  label: string;
  placeholder?: string;
  disabled?: boolean;
  /** A rounded chip-sized button (toolbars) instead of an underlined field. */
  pill?: boolean;
  /** Opens above the button (controls pinned to the bottom of the screen). */
  up?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const current = options.find((o) => o.value === value);

  useEffect(() => {
    if (!open) {
      // Keep the inert list only for its CSS exit, including rapid reopen and reduced motion.
      const animations = list.current?.getAnimations?.() ?? [];
      if (!animations.length) {
        setMounted(false);
        return;
      }
      let cancelled = false;
      void Promise.allSettled(
        animations.map((animation) => animation.finished),
      ).then(() => {
        if (!cancelled) setMounted(false);
      });
      return () => {
        cancelled = true;
      };
    }
    list.current?.focus();
    const away = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  const show = () => {
    setActive(Math.max(0, options.indexOf(current as Option<T>)));
    setMounted(true);
    setOpen(true);
  };
  const choose = (option: Option<T>) => {
    setOpen(false);
    button.current?.focus();
    if (option.value !== value) onChange(option.value);
  };
  const onKey = (event: KeyboardEvent) => {
    const last = options.length - 1;
    const moves: Record<string, number> = {
      ArrowDown: Math.min(last, active + 1),
      ArrowUp: Math.max(0, active - 1),
      Home: 0,
      End: last,
    };
    if (event.key in moves) setActive(moves[event.key]);
    else if (event.key === "Enter" || event.key === " ")
      choose(options[active]);
    else if (event.key === "Escape") {
      setOpen(false);
      button.current?.focus();
    } else return;
    event.preventDefault();
  };

  return (
    <div ref={root} className="relative">
      <button
        ref={button}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={name}
        disabled={disabled}
        onClick={() => (open ? setOpen(false) : show())}
        className={`${
          pill
            ? "h-8 rounded-full border border-line-soft bg-inset px-3 text-[12.5px] font-medium text-text-2 hover:text-ink"
            : field
        } flex max-w-full cursor-pointer items-center justify-between gap-2 text-left disabled:opacity-50`}
      >
        <span className={`truncate ${current ? "" : "text-meta"}`}>
          {current?.label ?? placeholder}
        </span>
        <span
          className={`text-text-3 transition-transform duration-150 ${open ? "rotate-180" : ""}`}
        >
          <ChevronDownIcon />
        </span>
      </button>
      {mounted && (
        <div
          hidden={!open}
          inert={!open}
          ref={list}
          id={listId}
          role="listbox"
          aria-label={name}
          aria-activedescendant={`${listId}-${active}`}
          tabIndex={-1}
          onKeyDown={onKey}
          className={`${popover} menu-motion absolute ${up ? "origin-bottom-left bottom-full mb-1" : "origin-top-left top-full mt-1"} left-0 z-30 flex max-h-[360px] w-full min-w-[220px] flex-col gap-0.5 overflow-y-auto p-1.5 outline-none`}
        >
          {options.map((option, index) => {
            const selected = option.value === value;
            return (
              // Keys go to the listbox (aria-activedescendant), so options take no focus.
              // biome-ignore lint/a11y/useKeyWithClickEvents: listbox handles the keyboard
              <div
                key={option.value}
                id={`${listId}-${index}`}
                role="option"
                tabIndex={-1}
                aria-selected={selected}
                onMouseEnter={() => setActive(index)}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(option)}
                className={`flex cursor-pointer items-start gap-2 rounded-xl px-2.5 py-2 ${
                  index === active ? "bg-inset" : ""
                }`}
              >
                <span className="flex min-w-0 flex-1 flex-col">
                  <span
                    className={`text-[13.5px] ${selected ? "font-medium text-ink" : "text-text"}`}
                  >
                    {option.label}
                  </span>
                  {option.hint && (
                    <span className="text-[12px] text-meta">{option.hint}</span>
                  )}
                </span>
                {selected && (
                  <span className="text-ink">
                    <CheckIcon size={15} />
                  </span>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** Asks before an action that cannot be undone (instead of window.confirm). */
export function ConfirmDialog({
  open,
  title,
  message,
  confirm,
  danger,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  message: string;
  confirm: string;
  danger?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog open={open} onClose={onClose} title={title}>
      <p className="m-0 text-[13.5px] text-text-2">{message}</p>
      <div className="mt-6 flex justify-end gap-2">
        <button type="button" className={btn.ghost} onClick={onClose}>
          취소
        </button>
        <button
          type="button"
          className={danger ? btn.danger : btn.cta}
          onClick={() => {
            onConfirm();
            onClose();
          }}
        >
          {confirm}
        </button>
      </div>
    </Dialog>
  );
}
