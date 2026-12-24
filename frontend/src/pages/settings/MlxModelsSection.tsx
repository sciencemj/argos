import { type FormEvent, useState } from "react";
import {
  type Job,
  type MlxModel,
  useDeleteMlxChatModel,
  useDownloadMlxChatModel,
  useJobs,
  useMlxModels,
  useMlxSettings,
  usePutMlxSettings,
  useUseMlxModel,
} from "../../api";
import {
  btn,
  Chip,
  ConfirmDialog,
  card,
  ErrorText,
  field,
  label,
  type Option,
  SelectMenu,
} from "../../ui";
import { JobProgress } from "./JobProgress";
import { ModelsLocationRow } from "./ModelsLocationRow";

const UNAVAILABLE: Record<string, string> = {
  mlx_platform:
    "앱 안 MLX 모델은 Apple Silicon Mac에서만 돌아요. Ollama 같은 로컬 연결을 쓰세요.",
  mlx_missing:
    "이 설치에는 MLX 대화 라이브러리(mlx-lm)가 없어요 (개발: uv sync). Ollama 같은 로컬 연결을 쓸 수 있어요.",
};

const ROLE: Record<MlxModel["role"], [string, string]> = {
  chat: ["대화", "기본 모델로 사용"],
  router: ["라우터", "라우터로 사용"],
};

const size = (bytes: number) =>
  bytes >= 1e9
    ? `${(bytes / 1e9).toFixed(1)} GB`
    : `${Math.round(bytes / 1e6)} MB`;

const FIT: Record<MlxModel["fit"], string> = {
  ok: "",
  tight: "빠듯해요",
  too_big: "메모리 부족",
};

/** The variant shown first: one in use, else one downloaded, else the recommended one. */
const firstPick = (variants: MlxModel[]) =>
  (
    variants.find((v) => v.in_use) ??
    variants.find((v) => v.state !== "absent") ??
    variants.find((v) => v.recommended) ??
    variants[0]
  ).key;

/** One model: its quantizations (`variants`, lowest quality first) behind a picker. */
function Row({
  variants,
  blocked,
  jobs,
}: {
  variants: MlxModel[];
  blocked: boolean;
  jobs: Job[];
}) {
  const [picked, setPicked] = useState(() => firstPick(variants));
  const model = variants.find((v) => v.key === picked) ?? variants[0];
  const progress = jobs.find((j) => j.id === model.job_id);
  const options: Option<string>[] = variants.map((v) => ({
    value: v.key,
    label: `${v.variant} · ${size(v.size)}`,
    hint: [
      v.recommended && "추천",
      v.state === "ready" && "받음",
      v.state === "downloading" && "받는 중",
      FIT[v.fit],
    ]
      .filter(Boolean)
      .join(" · "),
  }));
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
          {model.family || model.label}
        </span>
        <Chip>{role}</Chip>
        {variants.length > 1 ? (
          <SelectMenu
            label={`${model.family} 양자화`}
            value={model.key}
            options={options}
            onChange={setPicked}
            pill
          />
        ) : (
          <Chip>{size(model.size)}</Chip>
        )}
        {variants.length > 1 && model.recommended && <Chip>추천</Chip>}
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
            <JobProgress job={progress} label="받는 중" />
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
        {model.variant && model.quality && (
          <>
            <br />
            {model.variant}: {model.quality}
            {!model.verified && " · 이 판은 아직 직접 돌려 보지 않았어요"}
          </>
        )}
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

const LIMIT = { min: 1024, max: 32768 }; // the server checks the same range

/** How long an in-app model's answer may get; the next turn uses it. */
function AnswerLimit({ saved }: { saved: number }) {
  const put = usePutMlxSettings();
  const [value, setValue] = useState(String(saved));
  const submit = (event: FormEvent) => {
    event.preventDefault();
    put.mutate({ answer_tokens: Number(value) });
  };
  return (
    <form
      onSubmit={submit}
      className="flex flex-wrap items-end gap-3 border-t border-line-soft pt-3"
    >
      <label className="flex flex-col gap-1">
        <span className={label}>답 길이 한도 (토큰)</span>
        <input
          className={`${field} w-32`}
          type="number"
          min={LIMIT.min}
          max={LIMIT.max}
          step={1}
          inputMode="numeric"
          required
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      </label>
      <button type="submit" className={btn.outline} disabled={put.isPending}>
        저장
      </button>
      {put.isSuccess && (
        <span role="status" className="text-[12px] text-meta">
          저장했어요. 다음 답부터 써요.
        </span>
      )}
      <p className="m-0 basis-full text-[12px] text-meta">
        앱 안 MLX 모델에만 적용돼요(기본 8192, {LIMIT.min}–{LIMIT.max}). 생각
        켜기를 쓰면 생각할 몫이 이 위에 더해져요. 다른 연결은 그대로예요.
      </p>
      <ErrorText error={put.error} />
    </form>
  );
}

/** The catalog's variants grouped per model, in catalog order. */
function families(models: MlxModel[]): MlxModel[][] {
  const groups = new Map<string, MlxModel[]>();
  for (const m of models) {
    const name = m.family || m.label;
    groups.set(name, [...(groups.get(name) ?? []), m]);
  }
  return [...groups.values()];
}

/** The curated in-app MLX chat and router models: download, put to use, delete. */
export function MlxModelsSection() {
  const { data } = useMlxModels();
  const { data: jobs = [] } = useJobs();
  const { data: settings } = useMlxSettings();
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
          Ollama 없이 이 Mac 안에서 돌리는 대화·라우터 모델이에요. "이 Mac" 연결
          하나를 같이 쓰고, 받은 대화 모델은 모두 채팅에서 고를 수 있어요.
        </p>
      </div>
      <ModelsLocationRow />
      {data?.unavailable && (
        <p role="note" className="m-0 text-[12px] text-text-2">
          {UNAVAILABLE[data.unavailable]}
        </p>
      )}
      <ul className="m-0 list-none p-0">
        {families(data?.models ?? []).map((variants) => (
          <Row
            key={variants[0].key}
            variants={variants}
            blocked={data?.unavailable != null}
            jobs={jobs}
          />
        ))}
      </ul>
      {settings && <AnswerLimit saved={settings.answer_tokens ?? 8192} />}
    </section>
  );
}
