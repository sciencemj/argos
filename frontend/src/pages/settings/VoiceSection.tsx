import { useState } from "react";
import {
  type Job,
  useDeleteVoiceModel,
  useDownloadVoiceModel,
  useJobs,
  usePutVoiceSettings,
  useVoiceSettings,
  type VoiceModel,
} from "../../api";
import { t } from "../../i18n";
import {
  btn,
  Chip,
  ConfirmDialog,
  card,
  ErrorText,
  SectionTitle,
} from "../../ui";
import { JobProgress } from "./JobProgress";

const UNAVAILABLE: Record<string, string> = {
  mlx_platform: t(
    "앱 안 음성 인식은 Apple Silicon Mac에서만 돌아요. 명령 창 마이크는 브라우저 받아쓰기를 써요.",
    "In-app speech recognition only runs on Macs with Apple silicon. The command bar microphone uses the browser's dictation instead.",
  ),
  mlx_missing: t(
    "이 설치에는 MLX 음성 라이브러리(mlx-audio)가 없어요 (개발: uv sync). 명령 창 마이크는 브라우저 받아쓰기를 써요.",
    "This install doesn't have the MLX speech library, mlx-audio (development: uv sync). The command bar microphone uses the browser's dictation instead.",
  ),
};

const size = (bytes: number) =>
  bytes >= 1e9
    ? `${(bytes / 1e9).toFixed(1)} GB`
    : `${Math.round(bytes / 1e6)} MB`;

function Row({
  model,
  blocked,
  polish,
  progress,
}: {
  model: VoiceModel;
  blocked: boolean;
  polish: boolean;
  progress?: Job;
}) {
  const download = useDownloadVoiceModel();
  const remove = useDeleteVoiceModel();
  const save = usePutVoiceSettings();
  const [confirm, setConfirm] = useState(false);
  const busy = download.isPending || remove.isPending || save.isPending;
  return (
    <li className="flex flex-col gap-1.5 border-b border-line-soft py-3 last:border-b-0">
      <div className="flex min-h-9 flex-wrap items-center gap-2">
        <span className="text-[13.5px] font-medium text-ink">
          {model.label}
        </span>
        <Chip>{size(model.size)}</Chip>
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {model.state === "absent" && (
            <>
              <Chip>{t("없음", "Not installed")}</Chip>
              <button
                type="button"
                className={btn.outline}
                disabled={busy || blocked}
                onClick={() => download.mutate(model.key)}
              >
                {t("받기", "Download")}
              </button>
            </>
          )}
          {model.state === "downloading" && (
            <JobProgress job={progress} label={t("받는 중", "Downloading")} />
          )}
          {model.state === "in_use" && (
            <>
              <Chip>{t("사용 중", "In use")}</Chip>
              <button
                type="button"
                className={btn.ghost}
                disabled={busy}
                onClick={() =>
                  save.mutate({ model: null, polish_enabled: polish })
                }
              >
                {t("끄기", "Turn off")}
              </button>
            </>
          )}
          {model.state === "ready" && (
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
                onClick={() =>
                  save.mutate({ model: model.key, polish_enabled: polish })
                }
              >
                {t("사용", "Use")}
              </button>
            </>
          )}
        </span>
      </div>
      <span className="text-[12px] text-meta">
        {model.note} · {model.license}
      </span>
      <ErrorText error={download.error ?? remove.error ?? save.error} />
      <ConfirmDialog
        open={confirm}
        title={t(`${model.label}을(를) 지울까요?`, `Delete ${model.label}?`)}
        message={t(
          `이 Mac에 받은 파일(${size(model.size)})을 지워요. 다시 쓰려면 다시 받아야 해요.`,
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

/** In-app speech models for the command bar's mic, and the dictation cleanup toggle. */
export function VoiceSection() {
  const { data } = useVoiceSettings();
  const { data: jobs = [] } = useJobs();
  const save = usePutVoiceSettings();
  const polish = data?.polish_enabled ?? true;
  return (
    <section
      aria-labelledby="voice-models"
      className={`${card} flex flex-col gap-3 p-5`}
    >
      <SectionTitle
        id="voice-models"
        title={t("음성 인식 (로컬 MLX)", "Speech recognition (local MLX)")}
        hint={t(
          "명령 창 마이크를 누르는 동안 녹음해 이 Mac 안에서 받아써요. 소리는 저장하지 않아요. 고른 모델이 없으면 브라우저 받아쓰기를 써요.",
          "Press the command bar microphone to record, and your words are transcribed on this Mac. Audio isn't saved. With no model chosen, the browser's dictation is used.",
        )}
      />
      {data?.unavailable && (
        <p role="note" className="m-0 text-[12px] text-text-2">
          {UNAVAILABLE[data.unavailable]}
        </p>
      )}
      <label className="flex items-center gap-2 text-[13.5px] text-text-2">
        <input
          type="checkbox"
          className="size-4 shrink-0 accent-[var(--cta)]"
          checked={polish}
          disabled={!data || save.isPending}
          onChange={(e) =>
            save.mutate({
              model: data?.model ?? null,
              polish_enabled: e.target.checked,
            })
          }
        />
        {t(
          "음성 받아쓰기 자동 정리 (Typeless 방식 · 로컬 LLM)",
          "Clean up dictation automatically (like Typeless · local LLM)",
        )}
      </label>
      <p className="m-0 -mt-1.5 pl-6 text-[12px] text-meta">
        {t(
          "추임새·반복을 지우고 말하다 고친 부분은 고친 대로 남겨요. 라우터의 빠른 로컬 모델만 읽고, 없으면 원문 그대로 넣어요.",
          "Removes filler words and repeats. When you correct yourself, only the correction stays. Only the router's fast local model reads the text. Without one, your words go in unchanged.",
        )}
      </p>
      <ErrorText error={save.error} />
      <ul className="m-0 list-none p-0">
        {data?.models.map((m) => (
          <Row
            key={m.key}
            model={m}
            blocked={data.unavailable != null}
            polish={polish}
            progress={jobs.find((j) => j.id === m.job_id)}
          />
        ))}
      </ul>
    </section>
  );
}
