import { useState } from "react";
import {
  type MlxModel,
  useClassifierSettings,
  useMlxAction,
  useMlxModels,
  useSaveClassifier,
} from "../api";
import { tr } from "../i18n";
import { btn, ConfirmDialog, ErrorText } from "../ui";

const OFF = "";

const gb = (bytes: number) => `${(bytes / 1e9).toFixed(1)} GB`;

/** In-app MLX models for the inbox classifier, LMS summaries and course digests: each
 * downloads once into Argos's data folder and runs inside Argos, never on a server. */
export function MlxModels() {
  const catalog = useMlxModels();
  const current = useClassifierSettings();
  const save = useSaveClassifier();
  const action = useMlxAction();
  const [choice, setChoice] = useState<string | null>(null);
  const [removing, setRemoving] = useState<MlxModel | null>(null);

  const active =
    current.data?.provider === "mlx" && current.data.enabled
      ? current.data.model
      : OFF;
  const wasMlx = current.data?.provider === "mlx";
  const selected = choice ?? active;
  const changed = selected !== active || !wasMlx;
  const models = catalog.data?.models ?? [];
  const seconds = Math.round(catalog.data?.idle_unload ?? 60);

  if (catalog.data && !catalog.data.available) {
    return (
      <p className="m-0 rounded-2xl border border-dashed border-line px-4 py-3 text-[13px] text-text-3">
        {catalog.data.reason}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <p className="m-0 text-[12.5px] leading-relaxed text-text-3">
        {tr(
          `모델을 한 번 내려받으면 Argos 안에서 직접 돌려요. 입력과 캘린더 메모가 이 Mac 밖으로 나가지 않고, 한 번에 하나씩만 처리하며, ${seconds}초 동안 쓰지 않으면 메모리에서 내려가요.`,
          `Download a model once and Argos runs it itself: what you type and your calendar notes never leave this Mac. It handles one request at a time and leaves memory after ${seconds} seconds unused.`,
        )}
      </p>
      {catalog.isLoading && (
        <p className="m-0 text-[13px] text-meta">
          {tr("모델 목록을 불러오는 중…", "Loading models…")}
        </p>
      )}
      {catalog.isError && (
        <div className="flex items-center gap-3 rounded-2xl border border-dashed border-line px-4 py-3">
          <span className="flex grow flex-col gap-0.5">
            <span className="text-[13px] text-ink">
              {tr("모델 목록을 불러오지 못했어요", "Could not load the models")}
            </span>
            <ErrorText error={catalog.error} />
          </span>
          <button
            type="button"
            className={btn.outline}
            disabled={catalog.isFetching}
            onClick={() => void catalog.refetch()}
          >
            {tr("다시 시도", "Try again")}
          </button>
        </div>
      )}
      {models.map((m) => (
        <ModelRow
          key={m.key}
          model={m}
          selected={selected === m.key}
          busy={action.isPending}
          onSelect={() => setChoice(m.key)}
          onAction={(kind) =>
            kind === "delete"
              ? setRemoving(m)
              : action.mutate({ key: m.key, action: kind })
          }
        />
      ))}
      <label
        className={`flex cursor-pointer items-center gap-3 rounded-2xl border px-4 py-3 ${selected === OFF ? "border-line bg-inset" : "border-line-soft bg-card"}`}
      >
        <input
          type="radio"
          name="mlx-model"
          checked={selected === OFF}
          onChange={() => setChoice(OFF)}
          className="accent-[var(--ink)]"
        />
        <span className="flex grow flex-col gap-0.5">
          <span className="text-[13.5px] text-ink">
            {tr("분류 끄기", "Classification off")}
          </span>
          <span className="text-[12px] text-text-3">
            {tr(
              "메시지는 인박스에만 쌓이고 직접 정리해요",
              "Messages stay in the inbox for you to sort",
            )}
          </span>
        </span>
      </label>
      <ErrorText error={action.error ?? save.error} />
      <div className="flex items-center gap-3 pt-2">
        <button
          type="button"
          className={btn.cta}
          disabled={save.isPending || !changed}
          onClick={() =>
            save.mutate(
              { provider: "mlx", model: selected || null },
              { onSuccess: () => setChoice(null) },
            )
          }
        >
          {tr("저장", "Save")}
        </button>
        {save.isSuccess && !changed && (
          <span className="text-[12.5px] text-text-3">
            {tr(
              "저장했어요. 다음 메시지부터 적용돼요.",
              "Saved. It applies from the next message.",
            )}
          </span>
        )}
      </div>
      <ConfirmDialog
        open={removing !== null}
        title={tr("모델 삭제", "Delete model")}
        message={
          removing
            ? tr(
                `${removing.label} 파일(${gb(removing.size)})을 지울까요? 분류에 쓰는 중이면 분류도 꺼져요.`,
                `Delete the ${removing.label} files (${gb(removing.size)})? If the classifier uses it, classification turns off.`,
              )
            : ""
        }
        confirmLabel={tr("삭제", "Delete")}
        danger
        onConfirm={() => {
          if (removing) action.mutate({ key: removing.key, action: "delete" });
        }}
        onClose={() => setRemoving(null)}
      />
    </div>
  );
}

function ModelRow({
  model: m,
  selected,
  busy,
  onSelect,
  onAction,
}: {
  model: MlxModel;
  selected: boolean;
  busy: boolean;
  onSelect: () => void;
  onAction: (kind: "download" | "cancel" | "delete") => void;
}) {
  const ready = m.state === "ready" && m.supported;
  const percent = m.size
    ? Math.min(99, Math.floor((m.done / m.size) * 100))
    : 0;
  return (
    <div
      className={`flex flex-col gap-2 rounded-2xl border px-4 py-3 ${selected ? "border-line bg-inset" : "border-line-soft bg-card"}`}
    >
      <div className="flex items-center gap-3">
        <input
          type="radio"
          name="mlx-model"
          aria-label={m.label}
          checked={selected}
          disabled={!ready}
          onChange={onSelect}
          className="accent-[var(--ink)] disabled:opacity-40"
        />
        <span className="flex min-w-0 grow flex-col gap-0.5">
          <span className="font-mono text-[13.5px] text-ink">{m.label}</span>
          <span className="truncate text-[12px] text-text-3">
            {gb(m.size)} · {m.license} · {m.repo}
          </span>
        </span>
        {m.active && (
          <span className="text-[11.5px] whitespace-nowrap text-meta">
            {tr("사용 중", "In use")}
          </span>
        )}
        {!m.chat && (
          <span
            title={tr(
              "결정 모델이라 인박스 분류만 해요. 채팅·요약에는 쓰지 않아요",
              "A decision model: it sorts the inbox only, no chat or summaries",
            )}
            className="rounded-full bg-inset px-[9px] py-0.5 text-[11.5px] whitespace-nowrap text-text-2"
          >
            {tr("분류 전용", "Classification only")}
          </span>
        )}
        {m.loaded && (
          <span className="rounded-full bg-inset px-[9px] py-0.5 text-[11.5px] whitespace-nowrap text-text-2">
            {tr("메모리에 올라감", "In memory")}
          </span>
        )}
        {m.supported && m.state === "absent" && (
          <button
            type="button"
            className={btn.outline}
            disabled={busy}
            onClick={() => onAction("download")}
          >
            {tr("내려받기", "Download")}
          </button>
        )}
        {m.state === "failed" && m.supported && (
          <button
            type="button"
            className={btn.outline}
            disabled={busy}
            onClick={() => onAction("download")}
          >
            {tr("다시 받기", "Retry")}
          </button>
        )}
        {m.state === "downloading" && (
          <button
            type="button"
            className={btn.ghost}
            disabled={busy}
            onClick={() => onAction("cancel")}
          >
            {tr("취소", "Cancel")}
          </button>
        )}
        {m.state === "ready" && (
          <button
            type="button"
            className={btn.ghost}
            disabled={busy}
            onClick={() => onAction("delete")}
          >
            {tr("삭제", "Delete")}
          </button>
        )}
      </div>
      {m.state === "downloading" && (
        <div className="flex items-center gap-3 pl-7">
          <div
            role="progressbar"
            aria-label={tr(`${m.label} 내려받는 중`, `Downloading ${m.label}`)}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent}
            className="h-1.5 grow overflow-hidden rounded-full bg-line-soft"
          >
            <div
              className="h-full rounded-full bg-ink transition-[width]"
              style={{ width: `${percent}%` }}
            />
          </div>
          <span className="w-[120px] text-right font-mono text-[11.5px] text-meta">
            {gb(m.done)} / {gb(m.size)}
          </span>
        </div>
      )}
      {m.state === "failed" && m.error && (
        <span className="pl-7 text-[12px] text-danger">{m.error}</span>
      )}
      {!m.supported && m.reason && (
        <span className="pl-7 text-[12px] text-text-3">{m.reason}</span>
      )}
    </div>
  );
}
