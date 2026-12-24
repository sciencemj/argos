import type { Job } from "../../api";

export const bytes = (n: number) =>
  n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.round(n / 1e6)} MB`;

/** A model download's or move's progress: a bar, the percent to one decimal and, for
 * downloads, how much of how much. Before the first figures: the label and its log. */
export function JobProgress({
  job,
  label,
  sizes = true,
}: {
  job?: Job;
  label: string;
  sizes?: boolean;
}) {
  const total = job?.total ?? 0;
  const done = Math.min(job?.done ?? 0, total);
  const percent = total > 0 ? (done / total) * 100 : null;
  return (
    <span className="flex min-w-[180px] flex-1 flex-col gap-1">
      <span className="text-[12px] text-text-2 tabular-nums">
        {label}
        {percent === null
          ? job?.log?.length
            ? ` · ${job.log.at(-1)}`
            : "…"
          : ` ${percent.toFixed(1)}%${sizes ? ` · ${bytes(done)} / ${bytes(total)}` : ""}`}
      </span>
      <span
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent === null ? undefined : Math.round(percent)}
        className="h-1 overflow-hidden rounded-full bg-inset"
      >
        <span
          className="block h-full rounded-full bg-cta transition-[width] duration-500 ease-out motion-reduce:transition-none"
          style={{ width: `${percent ?? 0}%` }}
        />
      </span>
    </span>
  );
}
