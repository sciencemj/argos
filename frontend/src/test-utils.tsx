import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { vi } from "vitest";
import { setConversation } from "./conversation";
import { routes } from "./routes";

type Handler = (request: Request) => unknown;

/** Stubs fetch with JSON answers by "METHOD /path" (no query string); records requests. */
export function stubApi(handlers: Record<string, Handler | unknown>) {
  const requests: Request[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    requests.push(request);
    const { pathname } = new URL(request.url);
    const key = `${request.method} ${pathname}`;
    if (!(key in handlers)) return new Response("not found", { status: 404 });
    const handler = handlers[key];
    const body = await (typeof handler === "function"
      ? (handler as Handler)(request)
      : handler);
    return body instanceof Response ? body : Response.json(body);
  });
  return requests;
}

/** The desktop app around the page: `tell` sends an event of its own, as a menu item does;
 * `invoked` is what the page asked of it. */
export function stubDesktop(more: Record<string, unknown> = {}) {
  const heard = new Map<string, Set<(event: { payload: unknown }) => void>>();
  const invoked: [string, unknown][] = [];
  vi.stubGlobal("__TAURI__", {
    core: {
      invoke: async (command: string, args?: unknown) => {
        invoked.push([command, args]);
      },
    },
    event: {
      listen: async (
        event: string,
        handler: (event: { payload: unknown }) => void,
      ) => {
        const handlers = heard.get(event) ?? new Set();
        heard.set(event, handlers.add(handler));
        return () => handlers.delete(handler);
      },
    },
    ...more,
  });
  const tell = (event: string, payload: string) =>
    act(() => {
      for (const handler of heard.get(event) ?? []) handler({ payload });
    });
  return { tell, invoked, heard };
}

/** The app's modules loaded again in English. Use what it returns, and import whatever
 * else the test calls after it; what the test file imported at its top stays Korean.
 *
 *     const { renderApp, stubApi } = await english();
 *     const { formatSpan } = await import("./when");
 */
export async function english(): Promise<typeof import("./test-utils")> {
  vi.resetModules();
  localStorage.setItem("argos.language", "en");
  const utils = await import("./test-utils");
  localStorage.setItem("argos.language", "ko");
  return utils;
}

/** Opens with the messages without a thread on screen in the fixtures' spaces, as if that
 * conversation were in use; `fresh` opens the app as a user does, `keep` with what the
 * test opened. */
export function renderApp(path: string, { fresh = false, keep = false } = {}) {
  if (!keep)
    for (const id of ["s-today", "s-algo"])
      setConversation(id, fresh ? "new" : "default");
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { queryClient, router };
}
