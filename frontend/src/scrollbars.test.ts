import { fireEvent } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { watchScrollbars } from "./scrollbars";

// jsdom lays nothing out: the sizes are given by hand.
const size = (el: Element, sizes: Record<string, number>) => {
  for (const [name, value] of Object.entries(sizes))
    Object.defineProperty(el, name, { value, configurable: true });
};
const root = document.documentElement;
let resized: () => void;
let pane: HTMLElement;
let thumb: HTMLElement;
let probe: Element;
let open = false;

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(run: () => void) {
        resized = run;
      }
      observe() {}
    },
  );
  document.body.innerHTML =
    '<div class="overflow-y-auto"><button>줄</button></div>';
  pane = document.body.firstElementChild as HTMLElement;
  size(pane, { clientWidth: 200, clientHeight: 116, scrollHeight: 1116 });
  pane.getBoundingClientRect = () => new DOMRect(0, 0, 200, 116);
  watchScrollbars();
  thumb = document.querySelector(".scroll-thumb") as HTMLElement;
  probe = thumb.previousElementSibling as Element;
  open = false;
  thumb.showPopover = () => {
    open = true;
  };
  thumb.hidePopover = () => {
    open = false;
  };
});
afterEach(() => {
  size(probe, { offsetWidth: 0 });
  resized(); // the listeners stay on the document: this one does nothing any more
  document.body.innerHTML = "";
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
const plugMouse = () => {
  size(probe, { offsetWidth: 50, clientWidth: 35 });
  resized();
};

test("bars over the content are left to the system; a mouse plugged in changes that", () => {
  fireEvent.scroll(pane);
  expect(root).not.toHaveAttribute("data-bars");
  expect(open).toBe(false);

  plugMouse();
  expect(root).toHaveAttribute("data-bars");
  fireEvent.scroll(pane);
  expect(open).toBe(true);
  vi.advanceTimersByTime(900);
  expect(open).toBe(true);
  vi.advanceTimersByTime(200);
  expect(open).toBe(false);
});

test("the thumb shows at the edge, stays while pointed at, and drags without a click", () => {
  plugMouse();
  const row = pane.firstElementChild as HTMLElement;
  const click = vi.fn();
  row.addEventListener("click", click);

  fireEvent.pointerMove(row, { clientX: 100, clientY: 20 });
  expect(open).toBe(false);
  fireEvent.pointerMove(row, { clientX: 195, clientY: 20 });
  vi.advanceTimersByTime(3000);
  expect(open).toBe(true);

  // 100px of track, a 28px thumb: 72px of way for 1000px of content.
  fireEvent.pointerDown(row, { clientX: 195, clientY: 20, button: 0 });
  fireEvent.pointerMove(row, { clientX: 100, clientY: 56 });
  expect(pane.scrollTop).toBeCloseTo(500);
  fireEvent.pointerUp(row);
  fireEvent.click(row);
  expect(click).not.toHaveBeenCalled();
  vi.advanceTimersByTime(10);
  fireEvent.click(row);
  expect(click).toHaveBeenCalledOnce();
});
