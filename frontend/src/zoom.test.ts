import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  applyZoom,
  clampZoom,
  currentZoom,
  installZoom,
  nextZoom,
  readZoom,
  ZOOM_KEY,
  zoomShortcut,
} from "./zoom";

const tauri = window as unknown as { __TAURI__?: unknown };
let cleanup: (() => void) | undefined;
let setProperty: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  localStorage.clear();
  setProperty = vi.spyOn(CSSStyleDeclaration.prototype, "setProperty");
});
afterEach(() => {
  cleanup?.();
  cleanup = undefined;
  delete tauri.__TAURI__;
  vi.restoreAllMocks();
});

const press = (init: KeyboardEventInit) => {
  const event = new KeyboardEvent("keydown", {
    bubbles: true,
    cancelable: true,
    ...init,
  });
  document.body.dispatchEvent(event);
  return event;
};

test("zoom is clamped to 75–150% and rounded", () => {
  expect(clampZoom(0.5)).toBe(0.75);
  expect(clampZoom(2)).toBe(1.5);
  expect(clampZoom(Number.NaN)).toBe(1);
  expect(clampZoom(1.1000000000000001)).toBe(1.1);
  expect(nextZoom(1, "in")).toBe(1.1);
  expect(nextZoom(1, "out")).toBe(0.9);
  expect(nextZoom(1.5, "in")).toBe(1.5);
  expect(nextZoom(0.75, "out")).toBe(0.75);
  expect(nextZoom(0.8, "out")).toBe(0.75);
  expect(nextZoom(1.3, "reset")).toBe(1);
});

test("shortcuts: Cmd on macOS, Ctrl elsewhere, main row and number pad", () => {
  const mac = (init: Partial<KeyboardEvent>) =>
    zoomShortcut(
      {
        key: "",
        code: "",
        metaKey: true,
        ctrlKey: false,
        altKey: false,
        ...init,
      },
      true,
    );
  expect(mac({ key: "=", code: "Equal" })).toBe("in");
  expect(mac({ key: "+", code: "Equal" })).toBe("in"); // with Shift
  expect(mac({ key: "+", code: "NumpadAdd" })).toBe("in");
  expect(mac({ key: "-", code: "Minus" })).toBe("out");
  expect(mac({ key: "-", code: "NumpadSubtract" })).toBe("out");
  expect(mac({ key: "0", code: "Digit0" })).toBe("reset");
  expect(mac({ key: "0", code: "Numpad0" })).toBe("reset");
  expect(mac({ key: "a", code: "KeyA" })).toBeNull();
  expect(mac({ key: "=", code: "Equal", altKey: true })).toBeNull();
  expect(mac({ key: "=", code: "Equal", metaKey: false })).toBeNull();
  const other = { key: "=", code: "Equal", altKey: false };
  expect(zoomShortcut({ ...other, metaKey: false, ctrlKey: true }, false)).toBe(
    "in",
  );
  expect(
    zoomShortcut({ ...other, metaKey: true, ctrlKey: false }, false),
  ).toBeNull();
});

test("the saved level applies on boot and survives storage errors", () => {
  localStorage.setItem(ZOOM_KEY, "1.2");
  cleanup = installZoom();
  expect(currentZoom()).toBe(1.2);
  expect(setProperty).toHaveBeenLastCalledWith("zoom", "1.2");
  localStorage.setItem(ZOOM_KEY, "9");
  expect(readZoom()).toBe(1.5); // clamped
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  expect(readZoom()).toBe(1);
});

test("key presses zoom, persist and stop the browser's own zoom", () => {
  cleanup = installZoom();
  const mod = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)
    ? { metaKey: true }
    : { ctrlKey: true };
  const first = press({ key: "=", code: "Equal", ...mod });
  press({ key: "+", code: "NumpadAdd", ...mod });
  expect(first.defaultPrevented).toBe(true);
  expect(currentZoom()).toBe(1.2);
  expect(localStorage.getItem(ZOOM_KEY)).toBe("1.2");
  expect(setProperty).toHaveBeenLastCalledWith("zoom", "1.2");
  press({ key: "-", code: "Minus", ...mod });
  expect(localStorage.getItem(ZOOM_KEY)).toBe("1.1");
  press({ key: "0", code: "Digit0", ...mod });
  expect(currentZoom()).toBe(1);
  expect(localStorage.getItem(ZOOM_KEY)).toBeNull(); // 100% is the default
  const plain = press({ key: "=", code: "Equal" });
  expect(plain.defaultPrevented).toBe(false);
  expect(currentZoom()).toBe(1);
});

test("the desktop app zooms its web view natively", () => {
  const setZoom = vi.fn(() => Promise.resolve());
  tauri.__TAURI__ = { webview: { getCurrentWebview: () => ({ setZoom }) } };
  applyZoom(1.3);
  expect(setZoom).toHaveBeenCalledWith(1.3);
  expect(setProperty).not.toHaveBeenCalledWith("zoom", expect.anything());
});
