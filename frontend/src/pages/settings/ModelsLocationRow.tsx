import { useState } from "react";
import { useJobs, useModelsLocation, useSetModelsLocation } from "../../api";
import { t } from "../../i18n";
import { btn, Chip, Dialog, ErrorText, field, label } from "../../ui";
import { DownloadedModels } from "./DownloadedModels";
import { JobProgress, bytes as size } from "./JobProgress";

/** Where every in-app model (chat, router, search, speech) lives: change it, go back to
 * the default, and move the downloaded models along or only switch. */
export function ModelsLocationRow() {
  const { data } = useModelsLocation();
  const { data: jobs = [] } = useJobs();
  const set = useSetModelsLocation();
  const [editing, setEditing] = useState(false);
  const [path, setPath] = useState("");
  // The folder asked about (null: the default); undefined: no question open.
  const [asking, setAsking] = useState<string | null | undefined>(undefined);
  const [tidying, setTidying] = useState(false);
  if (!data) return null;
  const moving = jobs.find((j) => j.id === data.job_id);
  const last = jobs.find((j) => j.kind === "move");
  const busy = set.isPending || data.job_id != null;
  const apply = (target: string | null, move: boolean) =>
    set.mutate(
      { path: target, move },
      {
        onSuccess: () => {
          setEditing(false);
          setPath("");
        },
      },
    );
  const choose = (target: string | null) => {
    set.reset();
    if (data.size > 0 && !data.missing) setAsking(target);
    else apply(target, false);
  };
  return (
    <div className="flex flex-col gap-1.5 rounded-2xl bg-inset/60 px-4 py-3">
      <div className="flex min-h-9 flex-wrap items-center gap-2">
        <span className={label}>{t("저장 위치", "Storage location")}</span>
        {data.is_default && <Chip>{t("기본", "Default")}</Chip>}
        <span className="min-w-0 grow basis-60 break-all font-mono text-[12px] text-text-2">
          {data.path}
        </span>
        {!editing && (
          <span className="flex items-center gap-2">
            {data.size > 0 && !data.missing && (
              <button
                type="button"
                className={btn.ghost}
                disabled={busy}
                onClick={() => setTidying(true)}
              >
                {t("받은 모델 정리", "Clean up models")}
              </button>
            )}
            {!data.is_default && (
              <button
                type="button"
                className={btn.ghost}
                disabled={busy}
                onClick={() => choose(null)}
              >
                {t("기본 위치로", "Use default")}
              </button>
            )}
            <button
              type="button"
              className={btn.outline}
              disabled={busy}
              onClick={() => {
                set.reset();
                setEditing(true);
              }}
            >
              {t("바꾸기", "Change")}
            </button>
          </span>
        )}
      </div>
      {data.missing && (
        <p role="alert" className="m-0 text-[12px] text-danger">
          {t(
            "이 폴더를 찾을 수 없어요. 외장 드라이브라면 연결해 주세요. 그동안은 앱 안 모델을 쓰거나 받을 수 없어요. 다른 위치로 바꿀 수도 있어요.",
            "This folder can't be found. If it's on an external drive, connect the drive. Until then, you can't use or download in-app models. You can also change the location.",
          )}
        </p>
      )}
      {moving && (
        <div className="flex flex-col gap-1">
          <JobProgress
            job={moving}
            label={t("모델 옮기는 중", "Moving models")}
            sizes={false}
          />
          <span className="text-[12px] text-meta">
            {t(
              "활동 → 프로세스에서 취소할 수 있어요. 취소하면 원래 위치를 그대로 써요.",
              "You can cancel this in Activity. The original location then stays in use.",
            )}
          </span>
        </div>
      )}
      {!moving && last?.status === "failed" && (
        <p className="m-0 text-[12px] text-warn">
          {t(
            "지난번 옮기기는 실패해서 원래 위치를 그대로 쓰고 있어요",
            "The last move failed, so the original location is still in use",
          )}
          : {last.error}
        </p>
      )}
      {editing && (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (path.trim()) choose(path.trim());
          }}
        >
          <input
            className={`${field} font-mono text-[13px]`}
            aria-label={t("새 저장 위치", "New storage location")}
            placeholder={t(
              "/Volumes/외장 드라이브/Argos 모델",
              "/Volumes/External Drive/Argos Models",
            )}
            value={path}
            onChange={(e) => setPath(e.target.value)}
          />
          <span className="text-[12px] text-meta">
            {t(
              "있는 폴더의 전체 경로를 적어 주세요. Finder에서 폴더를 고른 뒤 ⌥⌘C로 경로를 복사해 붙여 넣을 수 있어요.",
              "Enter the full path of an existing folder. To copy it, select the folder in Finder and press ⌥⌘C.",
            )}
          </span>
          <span className="flex justify-end gap-2">
            <button
              type="button"
              className={btn.ghost}
              onClick={() => setEditing(false)}
            >
              {t("취소", "Cancel")}
            </button>
            <button
              type="submit"
              className={btn.outline}
              disabled={busy || !path.trim()}
            >
              {t("다음", "Next")}
            </button>
          </span>
        </form>
      )}
      <span className="text-[12px] text-meta">
        {t(
          "대화·라우터, 자료 검색, 음성 인식 모델이 모두 이 폴더에 저장돼요",
          "Chat, router, file search and speech recognition models are all stored in this folder",
        )}
        {data.size > 0
          ? t(` (지금 ${size(data.size)})`, ` (${size(data.size)} now)`)
          : ""}
        .
      </span>
      <ErrorText error={set.error} />
      <DownloadedModels open={tidying} onClose={() => setTidying(false)} />
      <Dialog
        open={asking !== undefined}
        onClose={() => setAsking(undefined)}
        title={t("받은 모델도 옮길까요?", "Move the downloaded models too?")}
      >
        <p className="m-0 text-[13.5px] text-text-2">
          {t(
            `옮기면 모델(${size(data.size)})을 새 위치에 복사하고 확인한 뒤 원래 위치의 모델 파일을 지워요. 다른 파일은 건드리지 않고, 중간에 멈추면 원래 위치를 그대로 써요.`,
            `Moving copies the models (${size(data.size)}) to the new location, checks them, then deletes the model files in the original one. Other files aren't touched. If the move stops partway, the original location stays in use.`,
          )}
        </p>
        <p className="m-0 mt-2 text-[13.5px] text-text-2">
          {t(
            "위치만 바꾸면 원래 파일은 그대로 남고, 새 위치에서 모델을 다시 받아야 해요.",
            "If you only change the location, the old files stay where they are and you'll have to download the models again in the new location.",
          )}
        </p>
        <div className="mt-6 flex flex-wrap justify-end gap-2">
          <button
            type="button"
            className={btn.ghost}
            onClick={() => setAsking(undefined)}
          >
            {t("취소", "Cancel")}
          </button>
          <button
            type="button"
            className={btn.outline}
            onClick={() => {
              apply(asking ?? null, false);
              setAsking(undefined);
            }}
          >
            {t("위치만 바꾸기", "Only change location")}
          </button>
          <button
            type="button"
            className={btn.cta}
            onClick={() => {
              apply(asking ?? null, true);
              setAsking(undefined);
            }}
          >
            {t("옮기기", "Move")}
          </button>
        </div>
      </Dialog>
    </div>
  );
}
