import {
  type MlxModel,
  useMlxModels,
  useMlxSettings,
  usePatchMlxSettings,
} from "./api";

/** Qwen4's turbo mode, for the settings page and the composer alike. The fastest one needs a
 * file that comes with the model, or later on its own: `missing` says which of them is not
 * there. Without it the server runs "on" in its place. */
export function useTurbo(model?: MlxModel) {
  const { data: settings } = useMlxSettings();
  const put = usePatchMlxSettings();
  if (!settings || !model) return undefined;
  const missing =
    model.state !== "ready"
      ? ("model" as const)
      : model.extra_size > 0
        ? ("file" as const)
        : undefined;
  const saved = settings.qwen4_turbo ?? "on";
  return {
    value: missing && saved === "extreme" ? "on" : saved,
    missing,
    set: (qwen4_turbo: typeof saved) => put.mutate({ qwen4_turbo }),
    error: put.error,
  };
}

/** The same by the model's name (undefined: not an in-app one). */
export function useTurboOf(repo?: string) {
  const { data: mlx } = useMlxModels(!!repo);
  return useTurbo(
    mlx?.models.find((m) => m.repo === repo && m.peak_memory > 0),
  );
}
