import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { vi } from "vitest";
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

export function renderApp(path: string) {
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
