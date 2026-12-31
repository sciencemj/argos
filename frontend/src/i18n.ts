// The interface's language. It is fixed for the life of a page (a change reloads it), so
// t() also works in tables at the top of a module. This file imports nothing of the app:
// what it imported would call t() before the language is known.

export type Language = "ko" | "en";

const KEY = "argos.language";

const isLanguage = (value: unknown): value is Language =>
  value === "ko" || value === "en";

function stored(): Language | null {
  try {
    const value = localStorage.getItem(KEY);
    return isLanguage(value) ? value : null;
  } catch {
    return null;
  }
}

function store(next: Language) {
  try {
    localStorage.setItem(KEY, next);
  } catch {
    // Storage can be unavailable (private mode): the server is asked at every start.
  }
}

let current: Language = stored() ?? "ko";

/** Both wordings side by side, where they are used: `t("저장", "Save")`. */
export const t = <T>(ko: T, en: T): T => (current === "en" ? en : ko);

export const language = () => current;

/** For Intl formats. */
export const locale = () => t("ko-KR", "en-US");

async function server(body?: { language: Language }): Promise<Language | null> {
  // Its own request: api.ts calls t() while it loads.
  const url = `${import.meta.env.BASE_URL}api/v1/settings/language`;
  const response = await fetch(
    new Request(new URL(url, location.origin), {
      ...(body && {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
      // A server that never answers must not keep the first screen empty.
      signal: AbortSignal.timeout(5000),
    }),
  );
  if (!response.ok) throw new Error(`language: ${response.status}`);
  const answer = (await response.json()) as { language: unknown };
  return isLanguage(answer.language) ? answer.language : null;
}

/** Another window or device may have changed it: this page follows the server. */
export async function followLanguage() {
  try {
    const saved = await server();
    if (!saved) await server({ language: current });
    if (!saved || saved === current) return;
    store(saved);
    // Still the old one there (storage that cannot be written): it would reload forever.
    if (stored() !== current) location.reload();
  } catch {
    // The page stays in the language it has.
  }
}

/** Decides the language before the rest of the app loads (main.tsx): the one of last time
 * at once, else the server's, else (a new install) the browser's, saved for next time. */
export async function loadLanguage() {
  if (stored()) void followLanguage();
  else {
    const own = /^ko\b/i.test(navigator.language) ? "ko" : "en";
    try {
      current = (await server()) ?? (await server({ language: own })) ?? own;
      store(current);
    } catch {
      current = own;
    }
  }
  document.documentElement.lang = current;
  // Another window of this origin (the quick command window) changed it.
  addEventListener("storage", (event) => {
    if (event.key === KEY && isLanguage(event.newValue))
      if (event.newValue !== current) location.reload();
  });
}

/** Saves the choice and opens the page again in it. */
export async function setLanguage(next: Language) {
  try {
    await server({ language: next });
  } catch {
    throw new Error(
      t(
        "언어를 바꾸지 못했어요. 다시 해 주세요.",
        "Couldn't change the language. Try again.",
      ),
    );
  }
  store(next);
  location.reload();
}
