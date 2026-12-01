import { QueryClient } from "@tanstack/react-query";
import { expect, test, vi } from "vitest";
import { invalidateFor } from "./api";

test("MLX load, unload and download events refresh the settings catalog", () => {
  const qc = new QueryClient();
  const spy = vi.spyOn(qc, "invalidateQueries");
  invalidateFor(qc, "mlx_model", "qwen3.5-2b");
  expect(spy).toHaveBeenCalledWith({ queryKey: ["settings", "mlx"] });
});

test("a corrected LMS notice refreshes the course digest", () => {
  const qc = new QueryClient();
  const spy = vi.spyOn(qc, "invalidateQueries");
  invalidateFor(qc, "lms_notice", "n1");
  expect(spy).toHaveBeenCalledWith({ queryKey: ["lms-digest"] });
});
