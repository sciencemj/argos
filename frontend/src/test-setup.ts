import "@testing-library/jest-dom/vitest";

// Before any module of the app loads: the tests read the Korean interface.
globalThis.localStorage?.setItem("argos.language", "ko");

// jsdom has <dialog> but not its modal API (the app's Dialog uses it).
if (
  typeof HTMLDialogElement !== "undefined" &&
  !HTMLDialogElement.prototype.showModal
) {
  HTMLDialogElement.prototype.showModal = function showModal(
    this: HTMLDialogElement,
  ) {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement) {
    this.removeAttribute("open");
    this.dispatchEvent(new Event("close"));
  };
}

// Unmount between tests (vitest runs without globals, so Testing Library cannot hook in).
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(cleanup);
// Settings open on the tab used last; each test starts without one.
afterEach(() => globalThis.localStorage?.removeItem("argos.settings-tab"));
