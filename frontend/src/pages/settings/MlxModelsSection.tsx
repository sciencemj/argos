import { useState } from "react";
import {
  type MlxModel,
  useDeleteMlxChatModel,
  useDownloadMlxChatModel,
  useJobs,
  useMlxModels,
  useUseMlxModel,
} from "../../api";
import { btn, Chip, ConfirmDialog, card, ErrorText } from "../../ui";
import { ModelsLocationRow } from "./ModelsLocationRow";

const UNAVAILABLE: Record<string, string> = {
  mlx_platform:
    "앱 안 MLX 모델은 Apple Silicon Mac에서만 돌아요. Ollama 같은 로컬 연결을 쓰세요.",
  mlx_missing:
    "이 설치에는 MLX 대화 라이브러리(mlx-lm)가 없어요 (개발: uv sync). Ollama 같은 로컬 연결을 쓸 수 있어요.",
};

const ROLE: Record<MlxModel["role"], [string, string]> = {
  chat: ["대화", "연결에 추가"],
  router: ["라우터", "라우터로 사용"],
};

const size = (bytes: number) =>
  bytes >= 1e9
    ? `${(bytes / 1e9).toFixed(1)} GB`
    : `${Math.round(bytes / 1e6)} MB`;

function Row({
  model,
  blocked,
  progress,
}: {
  model: MlxModel;
  blocked: boolean;
  progress?: string;
}) {
  const download = useDownloadMlxChatModel();
  const remove = useDeleteMlxChatModel();
  const use = useUseMlxModel();
  const [confirm, setConfirm] = useState(false);
  const busy = download.isPending || remove.isPending || use.isPending;
  const [role, action] = ROLE[model.role];
  return (
    <li className="flex flex-col gap-1.5 border-b border-line-soft py-3 last:border-b-0">
      <div className="flex min-h-9 flex-wrap items-center gap-2">
        <span className="text-[13.5px] font-medium text-ink">
          {model.label}
        </span>
        <Chip>{role}</Chip>
        <Chip>{size(model.size)}</Chip>
        {model.fit !== "ok" && (
          <span className="text-[12px] text-warn">
            {model.fit === "tight"
              ? "이 Mac에는 빠듯해요"
              : "이 Mac의 메모리로는 어려워요"}
          </span>
        )}
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {model.state === "absent" && <Chip>없음</Chip>}
          {model.state === "ready" && !model.in_use && <Chip>설치됨</Chip>}
          {model.state === "absent" && (
            <button
              type="button"
              className={btn.outline}
              disabled={busy || blocked}
              onClick={() => download.mutate(model.key)}
            >
              받기
            </button>
          )}
          {model.state === "downloading" && (
            <span className="text-[12px] text-text-2">
              받는 중{progress ? ` · ${progress}` : "…"}
            </span>
          )}
          {model.state === "ready" && model.in_use && <Chip>사용 중</Chip>}
          {model.state === "ready" && !model.in_use && (
            <>
              <button
                type="button"
                className={btn.ghost}
                disabled={busy}
                onClick={() => setConfirm(true)}
              >
                지우기
              </button>
              <button
                type="button"
                className={btn.outline}
                disabled={busy || blocked}
                onClick={() => use.mutate(model.key)}
              >
                {action}
              </button>
            </>
          )}
        </span>
      </div>
      <span className="text-[12px] text-meta">
        {model.note} · {model.license}
      </span>
      <ErrorText error={download.error ?? remove.error ?? use.error} />
      <ConfirmDialog
        open={confirm}
        title={`${model.label}을(를) 지울까요?`}
        message={`이 Mac에 받은 파일(${size(model.size)})을 지워요. 다시 쓰려면 다시 받아야 해요.`}
        confirm="지우기"
        danger
        onConfirm={() => {
          setConfirm(false);
          remove.mutate(model.key);
        }}
        onClose={() => setConfirm(false)}
      />
    </li>
  );
}

/** The curated in-app MLX chat and router models: download, put to use, delete. */
export function MlxModelsSection() {
  const { data } = useMlxModels();
  const { data: jobs = [] } = useJobs();
  return (
    <section
      aria-labelledby="mlx-models"
      className={`${card} flex flex-col gap-3 p-5`}
    >
      <div className="flex flex-col gap-1">
        <h2 id="mlx-models" className="m-0 text-[15px] font-medium text-ink">
          앱 안 MLX 모델
        </h2>
        <p className="m-0 text-[12px] text-meta">
          Ollama 없이 이 Mac 안에서 돌리는 대화·라우터 모델이에요. 받은 뒤
          누르면 바로 연결에 추가되고, 라우터 모델은 라우터로 쓰여요.
        </p>
      </div>
      <ModelsLocationRow />
      {data?.unavailable && (
        <p role="note" className="m-0 text-[12px] text-text-2">
          {UNAVAILABLE[data.unavailable]}
        </p>
      )}
      <ul className="m-0 list-none p-0">
        {data?.models.map((m) => (
          <Row
            key={m.key}
            model={m}
            blocked={data.unavailable != null}
            progress={jobs.find((j) => j.id === m.job_id)?.log?.at(-1)}
          />
        ))}
      </ul>
    </section>
  );
}
