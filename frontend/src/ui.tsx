import { type ReactNode, useEffect, useRef } from "react";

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

export function ErrorText({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="m-0 text-[12.5px] text-danger">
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
