import { type FormEvent, type ReactNode, useId, useState } from "react";
import {
  type Job,
  type MlxModel,
  type MlxSettings,
  useBudgets,
  useDeleteMlxChatModel,
  useDownloadMlxChatModel,
  useDownloadMlxExtra,
  useJobs,
  useMlxMemory,
  useMlxModels,
  useMlxSettings,
  usePatchBudget,
  usePatchMlxSettings,
  useUnloadMlx,
  useUseMlxModel,
} from "../../api";
import { t } from "../../i18n";
import { useTurbo } from "../../turbo";
import {
  btn,
  Chip,
  ConfirmDialog,
  card,
  ErrorText,
  field,
  label,
  type Option,
  SectionTitle,
  SelectMenu,
  VisionChip,
} from "../../ui";
import { DownloadProgress } from "./JobProgress";
import { ModelsLocationRow } from "./ModelsLocationRow";

const UNAVAILABLE: Record<string, string> = {
  mlx_platform: t(
    "앱 안 MLX 모델은 Apple Silicon Mac에서만 돌아요. Ollama 같은 로컬 연결을 쓰세요.",
    "In-app MLX models only run on Macs with Apple silicon. Use a local connection such as Ollama instead.",
  ),
  mlx_missing: t(
    "이 설치에는 MLX 대화 라이브러리(mlx-lm)가 없어요 (개발: uv sync). Ollama 같은 로컬 연결을 쓸 수 있어요.",
    "This install doesn't have the MLX chat library, mlx-lm (development: uv sync). You can use a local connection such as Ollama.",
  ),
};

const ROLE: Record<MlxModel["role"], [string, string]> = {
  chat: [t("대화", "Chat"), t("기본 모델로 사용", "Use as default")],
  router: [t("라우터", "Router"), t("라우터로 사용", "Use as router")],
};

const size = (bytes: number) =>
  bytes >= 1e9
    ? `${(bytes / 1e9).toFixed(1)} GB`
    : `${Math.round(bytes / 1e6)} MB`;

const FIT: Record<MlxModel["fit"], string> = {
  ok: "",
  tight: t("빠듯해요", "Tight fit"),
  too_big: t("메모리 부족", "Not enough memory"),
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
      v.recommended && t("추천", "Recommended"),
      v.state === "ready" && t("받음", "Downloaded"),
      v.state === "downloading" && t("받는 중", "Downloading"),
      FIT[v.fit],
    ]
      .filter(Boolean)
      .join(" · "),
  }));
  const download = useDownloadMlxChatModel();
  const extra = useDownloadMlxExtra();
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
        {model.vision && <VisionChip />}
        {variants.length > 1 ? (
          <SelectMenu
            label={t(`${model.family} 양자화`, `${model.family} quantization`)}
            value={model.key}
            options={options}
            onChange={setPicked}
            pill
          />
        ) : (
          <Chip>{size(model.size)}</Chip>
        )}
        {variants.length > 1 && model.recommended && (
          <Chip>{t("추천", "Recommended")}</Chip>
        )}
        {model.fit !== "ok" && (
          <span className="text-[12px] text-warn">
            {model.fit === "tight"
              ? t("이 Mac에는 빠듯해요", "Tight fit for this Mac")
              : t(
                  "이 Mac의 메모리로는 어려워요",
                  "Too big for this Mac's memory",
                )}
          </span>
        )}
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {model.state === "absent" && (
            <Chip>{t("없음", "Not installed")}</Chip>
          )}
          {model.state === "ready" && !model.in_use && (
            <Chip>{t("설치됨", "Installed")}</Chip>
          )}
          {model.state === "absent" && (
            <button
              type="button"
              className={btn.outline}
              disabled={busy || blocked}
              onClick={() => download.mutate(model.key)}
            >
              {t("받기", "Download")}
            </button>
          )}
          {model.state === "downloading" && <DownloadProgress job={progress} />}
          {model.state === "ready" && model.in_use && (
            <Chip>{t("사용 중", "In use")}</Chip>
          )}
          {model.state === "ready" && !model.in_use && (
            <>
              <button
                type="button"
                className={btn.ghost}
                disabled={busy}
                onClick={() => setConfirm(true)}
              >
                {t("지우기", "Delete")}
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
            {!model.verified &&
              t(
                " · 이 판은 아직 직접 돌려 보지 않았어요",
                " · We haven't tested this version yet",
              )}
          </>
        )}
      </span>
      {model.peak_memory > 0 && (model.state !== "absent" || !blocked) && (
        <Qwen4Settings model={model} />
      )}
      {model.extra_size > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="min-w-0 flex-1 basis-60 text-[12px] break-keep text-text-2">
            {t(
              "답의 정확도를 조금 높이는 파일이 새로 나왔어요. 받으면 터보 모드에서 최고 속도도 고를 수 있어요. 받지 않아도 지금처럼 쓸 수 있어요.",
              "A new file makes answers slightly more accurate. With it, you can also choose Fastest in turbo mode. Without it, everything works as before.",
            )}
          </span>
          {model.job_id ? (
            <DownloadProgress
              job={progress}
              stays={t(
                "이미 받은 모델은 그대로 쓸 수 있어요.",
                "The model you already have keeps working.",
              )}
            />
          ) : (
            <button
              type="button"
              className={btn.outline}
              disabled={extra.isPending || blocked}
              onClick={() => extra.mutate(model.key)}
            >
              {t("새 파일 받기", "Download new file")} ·{" "}
              {size(model.extra_size)}
            </button>
          )}
        </div>
      )}
      <ErrorText
        error={download.error ?? extra.error ?? remove.error ?? use.error}
      />
      <ConfirmDialog
        open={confirm}
        title={t(`${model.label} 모델을 지울까요?`, `Delete ${model.label}?`)}
        message={t(
          `이 Mac에 받은 파일(${size(model.size)})을 지워요. 다시 쓰려면 새로 받아야 해요.`,
          `This deletes the downloaded files (${size(model.size)}) from this Mac. To use the model again, you'll have to download it again.`,
        )}
        confirm={t("지우기", "Delete")}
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
function AnswerLimit({ settings }: { settings: MlxSettings }) {
  const put = usePatchMlxSettings();
  const [value, setValue] = useState(String(settings.answer_tokens ?? 8192));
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
        <span className={label}>
          {t("답 길이 한도 (토큰)", "Answer length limit (tokens)")}
        </span>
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
        {t("저장", "Save")}
      </button>
      {put.isSuccess && (
        <span role="status" className="text-[12px] text-meta">
          {t(
            "저장했어요. 다음 답부터 적용돼요.",
            "Saved. It applies from the next answer.",
          )}
        </span>
      )}
      <p className="m-0 basis-full text-[12px] text-meta">
        {t(
          `앱 안 MLX 모델에만 적용돼요(기본 8192, ${LIMIT.min}–${LIMIT.max}). 생각을 켜면 생각에 쓸 토큰이 여기에 더해져요. 다른 연결은 그대로예요.`,
          `Only for in-app MLX models (default 8192, ${LIMIT.min}–${LIMIT.max}). With thinking on, tokens for thinking are added on top. Other connections don't change.`,
        )}
      </p>
      <ErrorText error={put.error} />
    </form>
  );
}

const POOLS: Option<NonNullable<MlxSettings["qwen4_pool"]>>[] = [
  { value: "4.5", label: t("4.5 GB (기본)", "4.5 GB (default)") },
  { value: "3.0", label: "3.0 GB" },
];

type Context = `${NonNullable<MlxSettings["qwen4_context"]>}`;
const CONTEXTS: Option<Context>[] = [
  { value: "12000", label: t("짧게 · 12,000토큰", "Short · 12,000 tokens") },
  { value: "16000", label: t("보통 · 16,000토큰", "Medium · 16,000 tokens") },
  {
    value: "32000",
    label: t("길게 · 32,000토큰 (기본)", "Long · 32,000 tokens (default)"),
  },
  {
    value: "64000",
    label: t("아주 길게 · 64,000토큰", "Very long · 64,000 tokens"),
  },
];

const TURBO: Option<NonNullable<MlxSettings["qwen4_turbo"]>>[] = [
  { value: "off", label: t("끄기", "Off") },
  { value: "on", label: t("켜기 (기본)", "On (default)") },
  { value: "extreme", label: t("최고 속도", "Fastest") },
];

/** All that is set for Qwen4 only: its weights stay on the SSD, so the user chooses what it
 * may take. */
function Qwen4Settings({ model }: { model: MlxModel }) {
  const { data: settings } = useMlxSettings();
  const put = usePatchMlxSettings();
  const turbo = useTurbo(model);
  const [open, setOpen] = useState(false);
  const more = useId();
  if (!settings) return null;
  const why =
    turbo?.missing === "model"
      ? t(
          "Qwen4를 받으면 고를 수 있어요.",
          "Available once Qwen4 is downloaded.",
        )
      : turbo?.missing === "file"
        ? t(
            "아래의 새 파일을 받으면 고를 수 있어요.",
            "Available once the new file below is downloaded.",
          )
        : undefined;
  return (
    <div className="flex flex-col gap-2 pt-1">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <span className="flex items-center gap-2">
          <span className={label}>{t("대화 길이", "Conversation length")}</span>
          <SelectMenu
            label={t("Qwen4 대화 길이", "Qwen4 conversation length")}
            value={`${settings.qwen4_context ?? 32000}`}
            options={CONTEXTS}
            onChange={(value) =>
              put.mutate({
                qwen4_context: Number(value) as MlxSettings["qwen4_context"],
              })
            }
            pill
          />
        </span>
        <span className="flex items-center gap-2">
          <span className={label}>{t("담아 둘 메모리", "Kept in memory")}</span>
          <SelectMenu
            label={t("Qwen4를 담아 둘 메모리", "Memory for Qwen4")}
            value={settings.qwen4_pool ?? "4.5"}
            options={POOLS}
            onChange={(qwen4_pool) => put.mutate({ qwen4_pool })}
            pill
          />
        </span>
        <span className="flex items-center gap-2">
          <span className={label}>{t("터보 모드", "Turbo mode")}</span>
          <SelectMenu
            label={t("Qwen4 터보 모드", "Qwen4 turbo mode")}
            value={turbo?.value}
            options={TURBO.map((o) =>
              why && o.value === "extreme"
                ? { ...o, hint: why, disabled: true }
                : o,
            )}
            onChange={(mode) => turbo?.set(mode)}
            pill
          />
        </span>
        <button
          type="button"
          className={btn.ghost}
          aria-expanded={open}
          aria-controls={more}
          onClick={() => setOpen(!open)}
        >
          {open ? t("설정 접기", "Hide settings") : t("설정", "Settings")}
        </button>
      </div>
      <p role="status" className="m-0 text-[12px] text-text-2">
        {t(
          `메모리를 최대 약 ${size(model.peak_memory)} 써요.`,
          `Uses up to about ${size(model.peak_memory)} of memory.`,
        )}
      </p>
      <div id={more} hidden={!open} className="flex flex-col gap-3 pt-1">
        <p className="m-0 text-[12px] break-keep text-meta">
          {t(
            "대화 길이는 한 번에 읽는 글의 양이에요. 넘치면 앞부분은 요약해서 읽어요. 길수록 메모리를 더 쓰고, 긴 대화를 처음 읽을 때 오래 걸려요. 다음 답부터 적용돼요.",
            "Conversation length is how much text is read at once. When a conversation is longer than that, its beginning is read as a summary. A longer setting uses more memory, and a long conversation takes longer to read the first time. Applies from the next answer.",
          )}
        </p>
        <p className="m-0 text-[12px] break-keep text-meta">
          {t(
            "‘담아 둘 메모리’는 SSD에 있는 Qwen4에서 자주 쓰는 부분을 메모리에 올려 두는 크기예요. 3.0 GB로 줄이면 메모리를 약 1.5 GB 덜 쓰고, 답은 12~16% 느려져요. 답의 내용은 그대로예요. 답하는 중이 아닐 때 바뀌어요.",
            "“Kept in memory” sets how much memory holds the parts of Qwen4 that are used most. The rest stays on the SSD. At 3.0 GB, it uses about 1.5 GB less memory and answers come 12–16% slower. The answers stay the same. The change waits until no answer is being written.",
          )}
        </p>
        <p className="m-0 text-[12px] break-keep text-meta">
          {t(
            <>
              터보 모드를 켜면 답이 약 1.7배 빨리 나와요
              {model.extra_size > 0 && "(아래의 새 파일이 있을 때 잰 값)"}. 최고
              속도는 약 2배예요. 생각하지 않는 짧은 답에 알맞고, 생각하고 답할
              때는 결론이 늦게 나와 ‘켜기’보다 오래 걸릴 수 있어요. ‘끄기’일
              때와 답이 조금 다를 수 있어요. 다음 답부터 적용돼요.
            </>,
            <>
              With turbo mode on, answers come about 1.7 times as fast
              {model.extra_size > 0 && " (measured with the new file below)"}.
              “Fastest” is about 2 times as fast. It suits short answers without
              thinking; with thinking, the conclusion can come later than with
              “On”. Answers may differ slightly from “Off”. Applies from the
              next answer.
            </>,
          )}
          {why && ` ${t(`최고 속도는 ${why}`, `Fastest: ${why}`)}`}
        </p>
        <Switch
          name="qwen4_thoughts"
          on={settings.qwen4_thoughts ?? true}
          title={t("앞에서 한 생각도 기억하기", "Remember earlier thinking")}
        >
          {t(
            "긴 대화가 더 빨리 차고, 답이 몇 초 늦게 시작될 수 있어요. 끄면 저장해 둔 생각도 지워요.",
            "Long conversations fill up sooner, and answers may start a few seconds later. Turning this off also deletes the saved thinking.",
          )}
        </Switch>
      </div>
      <ErrorText error={put.error ?? turbo?.error} />
    </div>
  );
}

/** An on/off setting of the in-app models, saved at once. */
function Switch({
  name,
  on,
  title,
  children,
}: {
  name: "stop_repeats" | "qwen4_thoughts";
  on: boolean;
  title: string;
  children: ReactNode;
}) {
  const put = usePatchMlxSettings();
  const about = useId();
  return (
    <div className="flex flex-col gap-1">
      <label className="flex items-center gap-2 text-[13.5px] text-text-2">
        <input
          type="checkbox"
          className="size-4 shrink-0 accent-[var(--cta)]"
          checked={on}
          aria-describedby={about}
          disabled={put.isPending}
          onChange={(e) => put.mutate({ [name]: e.target.checked })}
        />
        {title}
      </label>
      <p id={about} className="m-0 pl-6 text-[12px] break-keep text-meta">
        {children}
      </p>
      <ErrorText error={put.error} />
    </div>
  );
}

// Minutes, as the server keeps them (-1: never).
const IDLE: Option<string>[] = [
  { value: "1", label: t("1분", "After 1 min") },
  { value: "5", label: t("5분", "After 5 min") },
  { value: "10", label: t("10분", "After 10 min") },
  { value: "30", label: t("30분", "After 30 min") },
  { value: "60", label: t("1시간", "After 1 hr") },
  { value: "-1", label: t("끄지 않음", "Never") },
];

/** When an unused model leaves memory, and what is in memory now. */
function Unload() {
  const { data: budgets } = useBudgets();
  const { data: memory } = useMlxMemory();
  const patch = usePatchBudget();
  const unload = useUnloadMlx();
  const policy = budgets?.find((b) => b.scope === "global");
  if (!policy) return null;
  const saved = String(policy.idle_unload_minutes ?? 5);
  // A time set before there was a list stays as it is.
  const options = IDLE.some((o) => o.value === saved)
    ? IDLE
    : [{ value: saved, label: t(`${saved}분`, `After ${saved} min`) }, ...IDLE];
  return (
    <div className="flex flex-col gap-2 border-t border-line-soft pt-3">
      <div className="flex flex-wrap items-center gap-3">
        <span className={label}>
          {t("안 쓰는 모델 내리기", "Unload unused models")}
        </span>
        <SelectMenu
          label={t("안 쓰는 모델 내리기", "Unload unused models")}
          value={saved}
          options={options}
          onChange={(value) =>
            patch.mutate({
              scope: "global",
              idle_unload_minutes: Number(value),
            })
          }
          pill
        />
      </div>
      <p className="m-0 text-[12px] text-meta">
        {t(
          "이 시간 동안 쓰지 않으면 메모리에서 내려요. 내린 뒤 첫 답은 모델을 다시 불러오느라 몇 초 더 걸려요.",
          "A model is unloaded from memory when it hasn't been used for this long. The next answer then takes a few seconds longer while it loads again.",
        )}
      </p>
      {memory && (
        <div className="flex min-h-9 flex-wrap items-center gap-3 text-[12px] text-text-2">
          <span>
            {memory.model
              ? t(
                  `지금 메모리에 있는 모델: ${memory.model} · ${size(memory.bytes)}`,
                  `In memory now: ${memory.model} · ${size(memory.bytes)}`,
                )
              : t(
                  "지금 메모리에 있는 모델이 없어요.",
                  "No model is in memory now.",
                )}
          </span>
          {memory.model && (
            <button
              type="button"
              className={btn.outline}
              disabled={memory.busy || unload.isPending}
              title={
                memory.busy
                  ? t("지금 쓰고 있어요", "In use right now")
                  : undefined
              }
              onClick={() => unload.mutate(undefined)}
            >
              {t("지금 내리기", "Unload now")}
            </button>
          )}
        </div>
      )}
      <ErrorText error={patch.error ?? unload.error} />
    </div>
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
      <SectionTitle
        id="mlx-models"
        title={t("앱 안 MLX 모델", "In-app MLX models")}
        hint={t(
          'Ollama 없이 이 Mac 안에서 돌리는 대화·라우터 모델이에요. "이 Mac" 연결 하나를 같이 쓰고, 받은 대화 모델은 모두 채팅에서 고를 수 있어요.',
          "Chat and router models that run on this Mac without Ollama. They share one connection, and you can pick any downloaded chat model in Chat.",
        )}
      />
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
      {settings && <AnswerLimit settings={settings} />}
      {settings && (
        <div className="border-t border-line-soft pt-3">
          <Switch
            name="stop_repeats"
            on={settings.stop_repeats ?? true}
            title={t(
              "같은 말을 반복하면 멈추기",
              "Stop answers that repeat themselves",
            )}
          >
            {t(
              "앱 안 모델이 똑같은 글을 끝없이 되풀이하면 답을 멈추고, 되풀이된 부분은 한 번만 남겨요. Qwen4는 잠시 멈추고, 다시 쓸지 계속할지 끝낼지 물어봐요.",
              "If an in-app model repeats the same text endlessly, its answer is stopped and the repeated part is kept only once. Qwen4 pauses and asks whether to rewrite, keep going or end.",
            )}
          </Switch>
        </div>
      )}
      <Unload />
    </section>
  );
}
