import { expect, test } from "vitest";
import { endOf } from "./motion";

test("a page still entering does not lengthen its scroller", () => {
  const main = document.createElement("main");
  main.innerHTML = '<div class="view-in"></div>';
  const view = main.firstElementChild as HTMLElement;
  const size = (scrollHeight: number, top: number, scrollTop = 0) => {
    Object.defineProperties(main, {
      scrollHeight: { value: scrollHeight, configurable: true },
      clientHeight: { value: 800, configurable: true },
    });
    main.scrollTop = scrollTop;
    view.getBoundingClientRect = () => ({ top }) as DOMRect;
  };
  size(806, 6); // 6px low, nothing to scroll
  expect(endOf(main)).toBe(0);
  size(1506, 6 - 700, 700); // the same, at the end of a long conversation
  expect(endOf(main)).toBe(700);
  size(1500, -700, 700);
  expect(endOf(main)).toBe(700);
});
