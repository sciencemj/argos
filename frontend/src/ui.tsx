import {
  createContext,
  type KeyboardEvent,
  type ReactNode,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { dragRegion } from "./desktop";
import { locale, t } from "./i18n";
import { CheckIcon, ChevronDownIcon, LockIcon } from "./icons";
import { formatWhen } from "./when";

// Shared class strings (docs/design-system.md 5): pill buttons, 24px cards, orange only
// on the one main action. Buttons never shrink or wrap ("내려받기" must not break).
const press =
  "inline-flex shrink-0 whitespace-nowrap items-center cursor-pointer transition-[color,background-color,border-color,scale] duration-150 active:scale-[0.97] disabled:cursor-default disabled:active:scale-100";
export const btn = {
  // Off, it is a quiet grey, not a washed-out orange.
  cta: `${press} h-9 gap-1.5 rounded-full bg-cta px-[18px] text-[13.5px] font-medium text-on-cta shadow-raised disabled:bg-inset disabled:text-meta disabled:shadow-none`,
  outline: `${press} h-9 gap-1.5 rounded-full border border-line bg-card px-4 text-[13.5px] font-medium text-text hover:border-step-3 disabled:opacity-50`,
  ghost: `${press} h-9 gap-1.5 rounded-full px-2.5 text-[13.5px] text-text-3 hover:text-ink disabled:opacity-50`,
  icon: `${press} size-8 justify-center rounded-lg text-text-3 hover:bg-inset hover:text-ink`,
  danger: `${press} h-9 gap-1.5 rounded-full border border-danger-line bg-danger-bg px-4 text-[13.5px] font-medium text-danger disabled:opacity-50`,
};

/** A line of text as a button or a link: 12px more height to press, none of it seen. */
export const reach =
  "relative before:absolute before:inset-x-0 before:-inset-y-1.5 before:content-['']";

export const card = "rounded-3xl border border-line-soft bg-card shadow-sm";

/** Every floating menu (select, context menu, model picker, slash menu): one surface. */
export const popover =
  "glass rounded-2xl border border-line bg-card shadow-lift";

export const field =
  "h-10 w-full border-0 border-b border-line bg-transparent px-0.5 text-[15px] text-text outline-none placeholder:text-meta focus:border-ink";

export const label = "text-[12px] font-medium text-meta";

/** The top of a settings card: its title, what stands beside it and what the card is for.
 * A button beside it is taller than the title, but takes no more room than it. */
export function SectionTitle({
  id,
  as: Heading = "h2",
  title,
  note,
  action,
  hint,
}: {
  id: string;
  as?: "h2" | "h3";
  title: string;
  note?: ReactNode;
  action?: ReactNode;
  hint?: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Heading id={id} className="m-0 text-[15px] font-medium text-ink">
          {title}
        </Heading>
        {note}
        {action && (
          <div className="-my-2 ml-auto flex items-center gap-2">{action}</div>
        )}
      </div>
      {hint && <p className="m-0 text-[12px] text-meta">{hint}</p>}
    </div>
  );
}

export function Chip({
  children,
  title,
}: {
  children: ReactNode;
  title?: string;
}) {
  return (
    <span
      title={title}
      className="rounded-full bg-inset px-[9px] py-0.5 text-[12px] font-medium whitespace-nowrap text-text-2"
    >
      {children}
    </span>
  );
}

/** On a model that takes pictures. */
export const VisionChip = () => (
  <Chip
    title={t("사진과 화면을 볼 수 있어요", "Can see pictures and the screen")}
  >
    {t("비전", "Vision")}
  </Chip>
);

/** Every page sits in this one column, so titles never jump between screens. */
export const column =
  "mx-auto flex w-full max-w-[840px] flex-col px-10 max-md:px-4";
/** With the sidebar folded it starts below the buttons at the top left. */
export const page = `${column} pt-10 max-md:pt-6 md:in-data-folded:pt-14`;

/** The layer over a page's scroller. What must stand still lives there: inside the
 * scroller, even a sticky element moves with the bounce at either end. */
export const Overlay = createContext<HTMLElement | null>(null);
export function Floating({ children }: { children: ReactNode }) {
  const layer = useContext(Overlay);
  return layer && createPortal(children, layer);
}

/** Names the browser tab; VoiceOver reads it when a page opens. */
export function usePageName(name: string) {
  useEffect(() => {
    document.title = `${name} · Argos`;
  }, [name]);
}

/** The page's title line; `children` is the quiet slot on its right. */
export function PageHeader({
  title,
  children,
}: {
  title: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div
      data-tauri-drag-region={dragRegion()}
      className="flex min-h-9 items-start gap-4 max-md:gap-3"
    >
      <h1 className="m-0 min-w-0 flex-1 text-[28px] leading-[1.35] font-normal tracking-[-0.03em] break-keep text-ink max-md:text-[24px]">
        {title}
      </h1>
      {children}
    </div>
  );
}

/** Tabs with one underline that slides to the chosen one. One Tab stop: ← → Home End move
 * and choose. `panel` is the id of the TabPanel they fill. */
export function Tabs<T extends string>({
  label: name,
  value,
  tabs,
  panel,
  onChange,
}: {
  label: string;
  value: T;
  tabs: readonly (readonly [T, ReactNode])[];
  panel?: string;
  onChange: (value: T) => void;
}) {
  const list = useRef<HTMLDivElement>(null);
  const [line, setLine] = useState<{ left: number; width: number }>();
  // biome-ignore lint/correctness/useExhaustiveDependencies: value moves the line
  useLayoutEffect(() => {
    const root = list.current;
    if (!root) return;
    const measure = () => {
      const tab = root.querySelector<HTMLElement>("[aria-selected=true]");
      if (tab)
        setLine({ left: tab.offsetLeft + 4, width: tab.offsetWidth - 8 });
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    // Fonts arriving and counts changing resize the tabs too.
    const observer = new ResizeObserver(measure);
    for (const tab of root.children) observer.observe(tab);
    return () => observer.disconnect();
  }, [value]);
  const onKey = (event: KeyboardEvent) => {
    const at = tabs.findIndex(([id]) => id === value);
    const moves: Record<string, number> = {
      ArrowLeft: (at - 1 + tabs.length) % tabs.length,
      ArrowRight: (at + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    };
    // ⌘← and the like stay the browser's.
    if (!(event.key in moves) || event.metaKey || event.ctrlKey || event.altKey)
      return;
    event.preventDefault();
    const to = moves[event.key];
    (list.current?.children[to] as HTMLElement | undefined)?.focus();
    onChange(tabs[to][0]);
  };
  return (
    <div
      ref={list}
      role="tablist"
      aria-label={name}
      onKeyDown={onKey}
      // 4px wider on both sides than its line: the strip cuts off what sticks out, and a
      // tab's focus outline needs the room.
      className="relative -mx-1 flex shrink-0 gap-5 overflow-x-auto bg-[linear-gradient(var(--line-soft),var(--line-soft))] bg-[length:calc(100%-8px)_1px] bg-bottom bg-no-repeat px-1 pb-px [scrollbar-width:none]"
    >
      {tabs.map(([id, text]) => (
        <button
          key={id}
          type="button"
          role="tab"
          id={panel && `${panel}-${id}`}
          aria-controls={panel}
          aria-selected={value === id}
          tabIndex={value === id ? 0 : -1}
          className={`-mx-1 h-10 shrink-0 cursor-pointer px-1 focus-visible:-outline-offset-2 text-[13.5px] whitespace-nowrap transition-colors duration-150 ${
            value === id ? "font-medium text-ink" : "text-text-3 hover:text-ink"
          }`}
          onClick={() => onChange(id)}
        >
          {text}
        </button>
      ))}
      {line && (
        <span
          aria-hidden="true"
          className="absolute bottom-px left-0 h-0.5 rounded-full bg-ink transition-[translate,width] duration-200 ease-out"
          style={{ width: line.width, translate: `${line.left}px 0` }}
        />
      )}
    </div>
  );
}

/** What the chosen tab shows; lays its parts out as the page does. */
export function TabPanel({
  id,
  tab,
  children,
}: {
  id: string;
  tab: string;
  children: ReactNode;
}) {
  return (
    <div
      role="tabpanel"
      id={id}
      aria-labelledby={`${id}-${tab}`}
      className="flex grow flex-col gap-6"
    >
      {children}
    </div>
  );
}

/** One of a few, side by side (theme, filters): the chosen one sits on a quiet plate. */
export const segment = (on: boolean) =>
  `${press} h-8 gap-1.5 rounded-lg px-3 text-[13.5px] ${
    on ? "bg-inset font-medium text-ink" : "text-text-3 hover:text-ink"
  }`;

// Agents' own muted colors, in the order the bots are listed; Argos itself is ink.
const BOT_COLORS = [
  "var(--tutor)",
  "var(--hermes-text)",
  "var(--codex-text)",
  "var(--claude-text)",
];
export function botColor(bots: { id: string }[], id?: string | null): string {
  const at = bots.findIndex((b) => b.id === id);
  return at < 0 ? "var(--ink)" : BOT_COLORS[at % BOT_COLORS.length];
}

export function BotDot({ color, busy }: { color: string; busy?: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={`size-[7px] shrink-0 rounded-full ${busy ? "busy-dot" : ""}`}
      style={{ background: color }}
    />
  );
}

export function Skeleton({ compact = false }: { compact?: boolean }) {
  return (
    <span role="status" className="flex flex-col gap-4 py-1">
      <span className="sr-only">{t("불러오는 중…", "Loading…")}</span>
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

/** A task's state as one mark that fills up: waiting, in progress, in review, done. */
export function TaskCheck({
  title,
  status,
  disabled,
  onChange,
}: {
  title: string;
  status: "todo" | "in_progress" | "review" | "done";
  disabled?: boolean;
  onChange: () => void;
}) {
  return (
    <span className="relative inline-flex size-[18px] shrink-0">
      <input
        type="checkbox"
        aria-label={t(`${title} 끝냄`, `${title} done`)}
        // The ring is 18px; the ::before makes 34px of it clickable.
        className="task-check relative size-full cursor-pointer appearance-none rounded-full border-[1.5px] border-step-3 before:absolute before:-inset-2 before:content-[''] checked:border-step-5 checked:bg-step-5 hover:border-ink forced-colors:appearance-auto"
        checked={status === "done"}
        disabled={disabled}
        onChange={onChange}
      />
      {(status === "in_progress" || status === "review") && (
        <span
          className={`pointer-events-none absolute inset-1 rounded-full forced-colors:hidden ${
            status === "review"
              ? "bg-[conic-gradient(var(--step-3)_75%,transparent_0)]"
              : "bg-[conic-gradient(var(--step-3)_50%,transparent_0)]"
          }`}
        />
      )}
      <span className="task-tick pointer-events-none absolute inset-0 grid place-items-center text-on-dark forced-colors:hidden">
        <CheckIcon size={12} />
      </span>
    </span>
  );
}

export function ErrorText({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="error-in m-0 text-[12px] text-danger">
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
      className="dialog-motion glass m-auto w-[420px] max-w-[calc(100vw-32px)] rounded-3xl border border-line-soft bg-card p-6 text-text shadow-lift backdrop:bg-black/30"
    >
      <h2 className="m-0 mb-5 text-[20px] font-normal tracking-[-0.02em] text-ink">
        {title}
      </h2>
      {children}
    </dialog>
  );
}

/** Empty state: one quiet line (docs/design-system.md 5.8). */
export function Empty({ children }: { children: ReactNode }) {
  return <p className="m-0 text-[13.5px] text-meta">{children}</p>;
}

const timeFormat = new Intl.DateTimeFormat(locale(), {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

/** Viewer's local time, e.g. "12. 6. 17:30"; "12/6, 17:30". */
export function formatTime(iso: string): string {
  return timeFormat.format(new Date(iso));
}

/** When a task is due, the way people say it; red once it has passed. */
export function DueLabel({
  at,
  done,
  now = new Date(),
}: {
  at: string | null;
  done?: boolean;
  now?: Date;
}) {
  if (!at) return null;
  const late = !done && new Date(at) < now;
  return (
    <span
      className={`shrink-0 text-[12px] whitespace-nowrap tabular-nums ${late ? "text-danger" : "text-meta"}`}
    >
      {late && <span className="sr-only">{t("지남 ", "Overdue ")}</span>}
      {formatWhen(at, now)}
    </span>
  );
}

const LOCALITY_LABEL = {
  device: t("이 기기", "This device"),
  lan: t("내 네트워크", "My network"),
  cloud: t("클라우드", "Cloud"),
} as const;

export type Locality = keyof typeof LOCALITY_LABEL;

export function localityLabel(locality: string): string {
  return LOCALITY_LABEL[locality as Locality] ?? locality;
}

/** Where a model runs. "클라우드" is a notice, not a danger: --warn, never rose. */
export function LocalityBadge({ locality }: { locality: string }) {
  return (
    <span
      className={`rounded-full bg-inset px-[9px] py-0.5 text-[12px] font-medium whitespace-nowrap ${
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
  icon?: ReactNode;
  disabled?: boolean; // shown, but not to be had now: `hint` says why
  /** Behind a padlock: picking it does this (goes to where it is unlocked) instead. */
  locked?: () => void;
};

/** The themed select (docs/design-system.md 5.3): an underlined field that opens a
 * listbox popover. ↑↓ Home End Enter Space Esc. */
export function SelectMenu<T extends string>({
  value,
  options,
  onChange,
  label: name,
  placeholder = t("선택", "Choose"),
  disabled,
  pill = false,
  up = false,
  end = false,
  icon,
  title,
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
  /** Lines its list up with the button's right edge (controls on the right of a row). */
  end?: boolean;
  /** An icon button, in place of one with the chosen option's name. */
  icon?: ReactNode;
  title?: string;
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
    if (option.disabled) return;
    setOpen(false);
    button.current?.focus();
    if (option.locked) option.locked();
    else if (option.value !== value) onChange(option.value);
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
        title={title}
        disabled={disabled}
        onClick={() => (open ? setOpen(false) : show())}
        className={
          icon
            ? `${btn.icon} disabled:opacity-50`
            : `${
                pill
                  ? "h-8 rounded-lg px-2 text-[12px] text-text-2 transition-colors hover:bg-inset hover:text-ink"
                  : field
              } flex max-w-full cursor-pointer items-center justify-between gap-2 text-left disabled:opacity-50`
        }
      >
        {icon ?? (
          <>
            <span className={`truncate ${current ? "" : "text-meta"}`}>
              {current?.label ?? placeholder}
            </span>
            <span
              className={`text-text-3 transition-transform duration-150 ${open ? "rotate-180" : ""}`}
            >
              <ChevronDownIcon />
            </span>
          </>
        )}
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
          className={`${popover} menu-motion absolute ${up ? "origin-bottom-left bottom-full mb-1 max-h-[min(360px,calc(100dvh-var(--titlebar,0px)-116px))]" : "origin-top-left top-full mt-1 max-h-[360px]"} ${end ? "right-0" : "left-0"} z-30 flex w-full min-w-[220px] flex-col gap-0.5 overflow-y-auto p-1.5 outline-none`}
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
                aria-disabled={option.disabled}
                onMouseEnter={() => setActive(index)}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(option)}
                className={`flex items-start gap-2 rounded-xl px-2.5 py-2 ${
                  index === active
                    ? "bg-inset in-focus-visible:outline-2 in-focus-visible:-outline-offset-2 in-focus-visible:outline-focus"
                    : ""
                } ${option.disabled ? "cursor-default" : "cursor-pointer"}`}
              >
                {option.icon && (
                  <span className="mt-0.5 shrink-0 text-text-2">
                    {option.icon}
                  </span>
                )}
                <span className="flex min-w-0 flex-1 flex-col">
                  <span
                    className={`text-[13.5px] ${option.disabled || option.locked ? "text-meta" : selected ? "font-medium text-ink" : "text-text"}`}
                  >
                    {option.label}
                  </span>
                  {option.hint && (
                    <span className="text-[12px] break-keep text-meta">
                      {option.hint}
                    </span>
                  )}
                </span>
                {selected && (
                  <span className="text-ink">
                    <CheckIcon size={15} />
                  </span>
                )}
                {option.locked && (
                  <span className="mt-0.5 shrink-0 text-text-2">
                    <LockIcon size={15} />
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
  dismiss = t("취소", "Cancel"),
  danger,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  message: string;
  confirm: string;
  dismiss?: string;
  danger?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog open={open} onClose={onClose} title={title}>
      <p className="m-0 whitespace-pre-line break-keep text-[13.5px] text-text-2">
        {message}
      </p>
      <div className="mt-6 flex justify-end gap-2">
        <button type="button" className={btn.ghost} onClick={onClose}>
          {dismiss}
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
