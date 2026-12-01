import { useState } from "react";
import { type MlxModel, useMlxAction, useMlxModels } from "../api";
import { tr } from "../i18n";
import { LocalityBadge } from "../locality";
import { btn, ConfirmDialog, ErrorText } from "../ui";

const gb = (bytes: number) => `${(bytes / 1e9).toFixed(1)} GB`;

/** In-app MLX model files (Settings → 모델 연결 → 이 Mac (MLX)): each downloads once into
 * Argos's data folder and runs inside Argos, never on a server. Picking one is done
 * where it is used: 인박스 분류, or the default chat model. */
export function MlxModels() {
  const catalog = useMlxModels();
  const action = useMlxAction();
  const [removing, setRemoving] = useState<MlxModel | null>(null);
  const models = catalog.data?.models ?? [];
  const seconds = Math.round(catalog.data?.idle_unload ?? 60);

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2 pt-1">
        <h3 className="m-0 grow text-[14px] font-medium text-ink">
          {tr("이 Mac (MLX) 모델", "This Mac (MLX) models")}
        </h3>
        <LocalityBadge locality="device" />
      </div>
      {catalog.data && !catalog.data.available ? (
        <p className="m-0 rounded-2xl border border-dashed border-line px-4 py-3 text-[13px] text-text-3">
          {catalog.data.reason}
        </p>
      ) : (
        <p className="m-0 text-[12.5px] leading-relaxed text-text-3">
          {tr(
            `모델을 한 번 내려받으면 Argos 안에서 직접 돌려요. 입력이 이 Mac 밖으로 나가지 않고, 한 번에 하나씩만 처리하며, ${seconds}초 동안 쓰지 않으면 메모리에서 내려가요. 인박스 분류나 기본 채팅 모델에서 골라 써요.`,
            `Download a model once and Argos runs it itself: what you type never leaves this Mac. It handles one request at a time and leaves memory after ${seconds} seconds unused. Pick it under Inbox classification or Default chat model.`,
          )}
        </p>
      )}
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
      {catalog.data?.available !== false &&
        models.map((m) => (
          <ModelRow
            key={m.key}
            model={m}
            busy={action.isPending}
            onAction={(kind) =>
              kind === "delete"
                ? setRemoving(m)
                : action.mutate({ key: m.key, action: kind })
            }
          />
        ))}
      <ErrorText error={action.error} />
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
  busy,
  onAction,
}: {
  model: MlxModel;
  busy: boolean;
  onAction: (kind: "download" | "cancel" | "delete") => void;
}) {
  const percent = m.size
    ? Math.min(99, Math.floor((m.done / m.size) * 100))
    : 0;
  return (
    <div className="flex flex-col gap-2 rounded-2xl border border-line-soft bg-card px-4 py-3">
      <div className="flex items-center gap-3">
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
        <div className="flex items-center gap-3">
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
        <span className="text-[12px] text-danger">{m.error}</span>
      )}
      {!m.supported && m.reason && (
        <span className="text-[12px] text-text-3">{m.reason}</span>
      )}
    </div>
  );
}
