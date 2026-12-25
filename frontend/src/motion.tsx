import {
  type ReactNode,
  type RefObject,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

// Movement CSS cannot do alone (docs/design-system.md 5.9). Everything here is off for
// people who ask for reduced motion, and where the browser lacks the API (tests).

export const calm = () =>
  typeof matchMedia !== "function" ||
  matchMedia("(prefers-reduced-motion: reduce)").matches;

const EASE = "cubic-bezier(0.2, 0.8, 0.2, 1)";

/** Rows and cards slide to their new place when a list is reordered, filtered or moved
 * between columns; new ones fade in. Give each a `data-flip` id and the list (their
 * closest positioned ancestor) this ref. */
export function useFlip<T extends HTMLElement>(): RefObject<T | null> {
  const root = useRef<T>(null);
  const places = useRef<Map<string, [number, number]> | null>(null);
  // Every render: any of them may have moved a row. offsetLeft/Top ignore transforms, so
  // an animation still running does not skew the measurement.
  useLayoutEffect(() => {
    if (!root.current) return;
    const before = places.current;
    const next = new Map<string, [number, number]>();
    for (const el of root.current.querySelectorAll<HTMLElement>(
      "[data-flip]",
    )) {
      const id = el.dataset.flip ?? "";
      const place: [number, number] = [el.offsetLeft, el.offsetTop];
      next.set(id, place);
      if (!before || calm() || !el.animate) continue;
      const old = before.get(id);
      if (!old)
        el.animate([{ opacity: 0, translate: "0 6px" }, {}], {
          duration: 200,
          easing: EASE,
        });
      else if (old[0] !== place[0] || old[1] !== place[1])
        el.animate(
          [
            { translate: `${old[0] - place[0]}px ${old[1] - place[1]}px` },
            { translate: "0 0" },
          ],
          { duration: 260, easing: EASE },
        );
    }
    places.current = next;
  });
  return root;
}

/** Text that arrives in bursts, shown at an even pace: each frame closes part of the gap,
 * so it never falls far behind the model. */
export function useSmoothText(text: string): string {
  const [shown, setShown] = useState(text.length); // coming back mid-reply does not retype it
  const behind = shown < text.length;
  useEffect(() => {
    if (!behind) return;
    if (calm()) return setShown(text.length);
    const frame = requestAnimationFrame(() =>
      setShown((n) =>
        Math.min(text.length, n + Math.ceil((text.length - n) / 10)),
      ),
    );
    return () => cancelAnimationFrame(frame);
  });
  return behind ? text.slice(0, shown) : text;
}

/** A box whose height follows its content smoothly (cards swapping in the tray). */
export function AutoHeight({ children }: { children: ReactNode }) {
  const inner = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState<number>();
  useLayoutEffect(() => {
    const el = inner.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setHeight(el.offsetHeight));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return (
    <div className="auto-height overflow-hidden" style={{ height }}>
      <div ref={inner}>{children}</div>
    </div>
  );
}

/** Says when the element with this ref has left through the top of its page. */
export function usePassed() {
  const [passed, setPassed] = useState(false);
  const mark = useCallback((el: HTMLElement | null) => {
    if (!el || typeof IntersectionObserver === "undefined") return;
    const scroller = el.closest("[data-scroller]");
    const observer = new IntersectionObserver((entries) => {
      const entry = entries[entries.length - 1];
      const top = scroller?.getBoundingClientRect().top ?? 0;
      setPassed(
        !entry.isIntersecting && entry.boundingClientRect.top < top + 1,
      );
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
      setPassed(false);
    };
  }, []);
  return [mark, passed] as const;
}

/** Follows a conversation to its end while the reader is there, and leaves them alone
 * once they scroll up. `end` jumps back; `away` says the end is out of sight. */
export function useFollowEnd(startAtEnd: boolean) {
  const content = useRef<HTMLElement>(null);
  const dock = useRef<HTMLDivElement>(null);
  const following = useRef(startAtEnd);
  const [away, setAway] = useState(false);
  const scroller = () =>
    content.current?.closest<HTMLElement>("[data-scroller]") ?? null;
  const end = () => {
    following.current = true;
    const main = scroller();
    main?.scrollTo?.({
      top: main.scrollHeight,
      behavior: calm() ? "auto" : "smooth",
    });
  };
  // Before the first paint, so a page never shows its top on the way to its end.
  useLayoutEffect(() => {
    const main = content.current?.closest<HTMLElement>("[data-scroller]");
    if (!main || typeof ResizeObserver === "undefined") return;
    const left = () => main.scrollHeight - main.scrollTop - main.clientHeight;
    let last = main.scrollTop;
    let height = main.scrollHeight;
    const onScroll = () => {
      if (left() < 80) following.current = true;
      // Up, and not because the page got shorter under the reader.
      else if (main.scrollTop < last - 2 && main.scrollHeight >= height)
        following.current = false;
      last = main.scrollTop;
      height = main.scrollHeight;
      setAway(left() > 240);
    };
    const root = document.documentElement;
    const observer = new ResizeObserver(() => {
      // The room the page keeps for the composer, which toasts float just above.
      root.style.setProperty("--dock", `${dock.current?.offsetHeight ?? 0}px`);
      if (following.current) main.scrollTop = main.scrollHeight;
      setAway(left() > 240);
    });
    if (content.current) observer.observe(content.current);
    if (dock.current) observer.observe(dock.current);
    main.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      observer.disconnect();
      main.removeEventListener("scroll", onScroll);
      root.style.removeProperty("--dock");
    };
  }, []);
  return { content, dock, away, end };
}
