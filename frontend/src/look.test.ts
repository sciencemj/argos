import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import html from "../index.html?raw";
import { spaces } from "./fixtures";
import glass from "./glass.css?raw";
import { setLook } from "./look";
import { renderApp, stubApi } from "./test-utils";

const root = document.documentElement;
const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/health": { status: "ok", version: "0" },
};

afterEach(() => {
  setLook("default");
  vi.unstubAllGlobals();
});

test("the style switches at once, is remembered, and the default leaves no trace", async () => {
  stubApi(base);
  renderApp("/settings?tab=system");
  const style = within(
    await screen.findByRole("region", { name: "화면 스타일" }),
  );
  const on = style.getByRole("button", { name: "리퀴드 글라스" });
  const off = style.getByRole("button", { name: "기본" });
  expect(off).toHaveAttribute("aria-pressed", "true");
  expect(root).not.toHaveAttribute("data-look");

  fireEvent.click(on);
  expect(root).toHaveAttribute("data-look", "glass");
  expect(localStorage.getItem("argos.look")).toBe("glass");
  expect(on).toHaveAttribute("aria-pressed", "true");

  fireEvent.click(off);
  expect(root).not.toHaveAttribute("data-look");
  expect(localStorage.getItem("argos.look")).toBeNull();
});

test("the command bar switches it both ways", async () => {
  stubApi(base);
  renderApp("/settings?tab=system");
  for (const [label, look] of [
    ["리퀴드 글라스 스타일로 바꾸기", "glass"],
    ["기본 스타일로 바꾸기", undefined],
  ] as const) {
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    fireEvent.click(await screen.findByRole("option", { name: RegExp(label) }));
    expect(root.dataset.look).toBe(look);
    expect(screen.queryByRole("dialog", { name: "명령" })).toBeNull();
  }
});

test("index.html sets the saved look before the first paint", () => {
  const script = /<script>([\s\S]*?)<\/script>/.exec(html)?.[1];
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  const run = new Function(script ?? "throw new Error('no script')");
  run();
  expect(root).not.toHaveAttribute("data-look");
  localStorage.setItem("argos.look", "glass");
  run();
  expect(root).toHaveAttribute("data-look", "glass");
});

test("every rule of glass.css is for the glass look only", () => {
  const css = glass.replace(/\/\*[\s\S]*?\*\//g, "");
  const selectors = [...css.matchAll(/([^{};]+)\{/g)]
    .map((m) => m[1].trim())
    .filter((s) => !s.startsWith("@"));
  expect(selectors.length).toBeGreaterThan(30);
  for (const selector of selectors)
    expect(selector).toContain('[data-look="glass"]');
});

test("the desktop app's data-solid makes the glass as solid as the media query", () => {
  const css = glass.replace(/\s+/g, " ");
  const query = "@media (prefers-reduced-transparency: reduce) { ";
  const rules = css.split(query)[1].split(" } @media")[0];
  expect(rules).toContain("backdrop-filter: none");
  expect(css).toContain(
    rules.replaceAll('[data-look="glass"]', '[data-look="glass"][data-solid]'),
  );
});
