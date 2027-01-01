import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";
import { basePath } from "./api";
import { connectBrowser } from "./browserStore";
import { registerServiceWorker } from "./push";
import { connectRealtime } from "./realtime";
import { routes } from "./routes";
import { watchScrollbars } from "./scrollbars";

const queryClient = new QueryClient({
  // Realtime events invalidate what changed; no polling needed.
  defaultOptions: { queries: { staleTime: 60_000, retry: 1 } },
});
connectRealtime(queryClient);
connectBrowser();
registerServiceWorker();
watchScrollbars();

const router = createBrowserRouter(routes, { basename: basePath || "/" });

const root = document.getElementById("root");
if (root)
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  );
