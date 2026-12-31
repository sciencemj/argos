import { afterEach, beforeEach, expect, test, vi } from "vitest";

const KEY = "argos.language";
const PATH = "/api/v1/settings/language";
const reload = vi.fn();
let saved: string | null; // what the server has
let puts: string[];
let heard: (event: Partial<StorageEvent>) => void; // the newest page's storage listener

beforeEach(() => {
  vi.resetModules();
  localStorage.clear();
  saved = null;
  puts = [];
  reload.mockReset();
  vi.stubGlobal("location", { origin: "http://localhost:3000", reload });
  vi.stubGlobal("addEventListener", (_: string, listener: typeof heard) => {
    heard = listener;
  });
  vi.stubGlobal("fetch", async (request: Request) => {
    expect(new URL(request.url).pathname).toBe(PATH);
    if (request.method === "PUT") {
      saved = ((await request.json()) as { language: string }).language;
      puts.push(saved);
    }
    return Response.json({ language: saved });
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const browser = (language: string) =>
  vi.spyOn(navigator, "language", "get").mockReturnValue(language);

/** A page that opens now: the module as it is after loadLanguage(). */
async function open() {
  vi.resetModules();
  const i18n = await import("./i18n");
  await i18n.loadLanguage();
  return i18n;
}

test("last time's language is there before the server answers", async () => {
  localStorage.setItem(KEY, "en");
  vi.stubGlobal("fetch", () => new Promise(() => {}));
  const { t, language, locale } = await open();
  expect([t("저장", "Save"), language(), locale()]).toEqual([
    "Save",
    "en",
    "en-US",
  ]);
  expect(document.documentElement.lang).toBe("en");
});

test("a server with another language wins, with one reload", async () => {
  localStorage.setItem(KEY, "ko");
  saved = "en";
  expect((await open()).language()).toBe("ko"); // what is on screen stays whole
  await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  expect(localStorage.getItem(KEY)).toBe("en");

  expect((await open()).language()).toBe("en"); // the reloaded page
  await new Promise((done) => setTimeout(done, 20));
  expect(reload).toHaveBeenCalledTimes(1);
  expect(puts).toEqual([]);
});

test("storage that cannot be written never reloads in a loop", async () => {
  localStorage.setItem(KEY, "ko");
  saved = "en";
  const write = vi
    .spyOn(Storage.prototype, "setItem")
    .mockImplementation(() => {
      throw new Error("full");
    });
  await open();
  await vi.waitFor(() => expect(write).toHaveBeenCalled());
  await new Promise((done) => setTimeout(done, 20));
  expect(reload).not.toHaveBeenCalled();
});

test("a first run takes the server's language, else the browser's", async () => {
  browser("ko-KR");
  saved = "en";
  expect((await open()).language()).toBe("en");
  expect([localStorage.getItem(KEY), puts]).toEqual(["en", []]);

  for (const [browsers, own] of [
    ["ko-KR", "ko"],
    ["ko", "ko"],
    ["kok-IN", "en"], // Konkani
    ["fr-FR", "en"],
  ]) {
    localStorage.clear();
    saved = null;
    puts = [];
    browser(browsers);
    expect((await open()).language()).toBe(own);
    expect([localStorage.getItem(KEY), saved, puts]).toEqual([own, own, [own]]);
  }
  expect(reload).not.toHaveBeenCalled();
});

test("without the server a first run saves nothing", async () => {
  browser("en-US");
  vi.stubGlobal("fetch", async () => new Response("", { status: 502 }));
  expect((await open()).language()).toBe("en");
  expect(localStorage.getItem(KEY)).toBeNull();
});

test("without storage every start asks the server", async () => {
  vi.stubGlobal("localStorage", {
    getItem() {
      throw new Error("denied");
    },
    setItem() {
      throw new Error("denied");
    },
  });
  saved = "en";
  const { language, setLanguage } = await open();
  expect(language()).toBe("en");
  await setLanguage("ko");
  expect(reload).toHaveBeenCalledTimes(1);
  expect((await open()).language()).toBe("ko");
  expect(reload).toHaveBeenCalledTimes(1);
});

test("a choice is saved, and other windows follow it", async () => {
  localStorage.setItem(KEY, "ko");
  saved = "ko";
  const { setLanguage } = await open();
  await setLanguage("en");
  expect([saved, localStorage.getItem(KEY)]).toEqual(["en", "en"]);
  expect(reload).toHaveBeenCalledTimes(1);

  // The same change as another window sees it.
  reload.mockReset();
  heard({ key: "argos.theme", newValue: "dark" });
  heard({ key: KEY, newValue: "ko" });
  heard({ key: KEY, newValue: null });
  expect(reload).not.toHaveBeenCalled();
  heard({ key: KEY, newValue: "en" });
  expect(reload).toHaveBeenCalledTimes(1);
});

test("a choice the server does not take changes nothing", async () => {
  localStorage.setItem(KEY, "ko");
  const { setLanguage } = await open();
  vi.stubGlobal("fetch", async () => new Response("", { status: 500 }));
  await expect(setLanguage("en")).rejects.toThrow("언어를 바꾸지 못했어요");
  expect(localStorage.getItem(KEY)).toBe("ko");
  expect(reload).not.toHaveBeenCalled();
});
