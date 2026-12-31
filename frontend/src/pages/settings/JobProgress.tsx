import { useState } from "react";
import { type Job, useCancelJob } from "../../api";
import { t } from "../../i18n";
import { btn, ConfirmDialog, ErrorText } from "../../ui";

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

/** A download under way, and its cancel. When it ends, whichever way, the row that shows
 * this shows something else, and an open question goes with it. */
export function DownloadProgress({
  job,
  stays = "",
}: {
  job?: Job;
  /** What a cancel does not touch. */
  stays?: string;
}) {
  const cancel = useCancelJob();
  const [asking, setAsking] = useState(false);
  const sent = cancel.variables === job?.id && !cancel.isError;
  return (
    <>
      <JobProgress
        job={job}
        label={
          job && sent
            ? t("취소하는 중", "Canceling")
            : t("받는 중", "Downloading")
        }
      />
      {job && (
        <button
          type="button"
          className={btn.ghost}
          aria-label={t(`${job.name} 취소`, `Cancel: ${job.name}`)}
          disabled={sent}
          onClick={() => setAsking(true)}
        >
          {t("취소", "Cancel")}
        </button>
      )}
      <ErrorText error={cancel.error} />
      <ConfirmDialog
        open={asking}
        title={t("받기를 취소할까요?", "Cancel the download?")}
        message={`${t("지금까지 받은 파일을 지워요. 다시 받으면 처음부터 받아요.", "This deletes what has been downloaded so far. Downloading again starts from the beginning.")}${stays && ` ${stays}`}`}
        confirm={t("받기 취소", "Cancel download")}
        dismiss={t("계속 받기", "Keep downloading")}
        danger
        onConfirm={() => job && cancel.mutate(job.id)}
        onClose={() => setAsking(false)}
      />
    </>
  );
}
