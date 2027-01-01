/** Vertical scroll bars, for every scroller at once.
 *
 * Where macOS draws its bars over the content (a trackpad) they are the system's own and
 * nothing here runs. Where it keeps room for them (a mouse, or "always"), index.css hides
 * them by `data-bars` and one thumb is drawn instead: over the scroller that moves or whose
 * edge is pointed at, gone a second later, and never taking any room. */

// The same list as in index.css.
const SCROLLERS =
  '[class*="overflow-y-auto"], [class*="overflow-auto"], textarea, dialog';
const STRIP = 12; // from the right edge: points at the bar, and grabs it
const WIDTH = 6;
const GAP = 2; // to the edge
const STAY_MS = 1000;
const SHORTEST = 28;

/** Where the thumb stands in the window, or null if there is nothing to scroll. */
function measure(el: HTMLElement) {
  const room = el.scrollHeight - el.clientHeight;
  if (!el.isConnected || !el.clientHeight || room < 1) return null;
  const box = el.getBoundingClientRect();
  // Inside a rounded corner, its own or that of the menu around it (16px).
  const round = Number.parseFloat(getComputedStyle(el).borderTopRightRadius);
  const inset = Math.min(Math.max(8, (round || 0) * 0.65), el.clientHeight / 4);
  const track = el.clientHeight - inset * 2;
  const height = Math.min(
    track,
    Math.max(SHORTEST, (track * el.clientHeight) / el.scrollHeight),
  );
  const part = Math.min(1, Math.max(0, el.scrollTop / room));
  return {
    right: box.left + el.clientLeft + el.clientWidth,
    top: box.top + el.clientTop + inset + part * (track - height),
    height,
    /** How far the content goes for each pixel of the thumb. */
    ratio: track > height ? room / (track - height) : 0,
  };
}

export function watchScrollbars() {
  if (typeof ResizeObserver === "undefined") return;
  const thumb = document.createElement("div");
  thumb.className = "scroll-thumb";
  thumb.ariaHidden = "true";
  thumb.popover = "manual"; // the top layer: also over an open dialog
  // A scroller of its own shows what the system does; its content gets narrower when a
  // mouse is plugged in.
  const probe = document.createElement("div");
  probe.ariaHidden = "true";
  probe.style.cssText =
    "position:fixed;top:0;left:0;width:50px;height:50px;overflow:scroll;visibility:hidden;pointer-events:none";
  const inside = probe.appendChild(document.createElement("div"));
  inside.style.height = "1px";
  document.body.append(probe, thumb);

  let on = false;
  let shown: HTMLElement | null = null;
  let until = 0;
  let pointed = false;
  let drag: { y: number; top: number } | null = null;

  const hide = () => {
    shown = null;
    pointed = false;
    drag = null;
    thumb.hidePopover?.();
  };
  // Runs only while the thumb is seen, so it follows a panel that slides or a menu that
  // closes.
  const draw = () => {
    if (!shown) return;
    const at = measure(shown);
    if (!at || (!pointed && !drag && performance.now() > until)) return hide();
    thumb.style.width = `${WIDTH}px`;
    thumb.style.height = `${at.height}px`;
    thumb.style.translate = `${at.right - GAP - WIDTH}px ${at.top}px`;
    requestAnimationFrame(draw);
  };
  const show = (el: HTMLElement) => {
    // The page behind an open dialog can move by itself; its bar stays behind too.
    if (!el.closest("dialog") && document.querySelector("dialog[open]")) return;
    until = performance.now() + STAY_MS;
    if (shown === el || drag || !measure(el)) return;
    const running = shown !== null;
    if (running) thumb.hidePopover?.(); // shown again, it is above a dialog opened since
    shown = el;
    thumb.showPopover?.();
    if (!running) draw();
  };

  const check = () => {
    on = probe.offsetWidth > probe.clientWidth;
    document.documentElement.toggleAttribute("data-bars", on);
    if (!on) hide();
  };
  check();
  new ResizeObserver(check).observe(inside);
  // An engine may leave a scroller that is already drawn as it was: lay the probe out anew.
  window.addEventListener("focus", () => {
    probe.style.display = "none";
    void probe.offsetWidth;
    probe.style.display = "";
    check();
  });

  document.addEventListener(
    "scroll",
    (event) => {
      const el = event.target;
      if (on && el instanceof HTMLElement && el.matches(SCROLLERS)) show(el);
    },
    { capture: true, passive: true },
  );

  /** The scroller whose right edge is under the pointer. */
  const edge = (event: PointerEvent) => {
    let el = (event.target as Element | null)?.closest?.<HTMLElement>(
      SCROLLERS,
    );
    while (el) {
      const at = measure(el);
      if (at && event.clientX <= at.right && event.clientX > at.right - STRIP)
        return { el, at };
      el = el.parentElement?.closest<HTMLElement>(SCROLLERS);
    }
  };
  document.addEventListener("pointermove", (event) => {
    if (!on) return;
    if (drag && shown) {
      const at = measure(shown);
      if (at) shown.scrollTop = drag.top + (event.clientY - drag.y) * at.ratio;
      return;
    }
    const found = event.buttons === 0 ? edge(event) : undefined;
    if (found) show(found.el);
    pointed = found !== undefined;
  });
  document.documentElement.addEventListener("pointerleave", () => {
    pointed = false;
  });

  document.addEventListener(
    "pointerdown",
    (event) => {
      if (!on || !shown || event.button !== 0) return;
      const found = edge(event);
      if (found?.el !== shown) return;
      const { top, height } = found.at;
      if (event.clientY < top || event.clientY > top + height) return;
      // The bar is pressed, not the row under it.
      event.preventDefault();
      event.stopPropagation();
      drag = { y: event.clientY, top: shown.scrollTop };
      (event.target as Element).setPointerCapture?.(event.pointerId);
      const noClick = (click: Event) => {
        click.preventDefault();
        click.stopPropagation();
      };
      document.addEventListener("click", noClick, true);
      const end = () => {
        drag = null;
        until = performance.now() + STAY_MS;
        document.removeEventListener("pointerup", end, true);
        document.removeEventListener("pointercancel", end, true);
        setTimeout(() => document.removeEventListener("click", noClick, true));
      };
      document.addEventListener("pointerup", end, true);
      document.addEventListener("pointercancel", end, true);
    },
    true,
  );
}
