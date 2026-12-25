import { useState } from "react";
import { useJobs, useModelsLocation, useSetModelsLocation } from "../../api";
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
        <span className={label}>저장 위치</span>
        {data.is_default && <Chip>기본</Chip>}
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
                받은 모델 정리
              </button>
            )}
            {!data.is_default && (
              <button
                type="button"
                className={btn.ghost}
                disabled={busy}
                onClick={() => choose(null)}
              >
                기본 위치로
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
              바꾸기
            </button>
          </span>
        )}
      </div>
      {data.missing && (
        <p role="alert" className="m-0 text-[12px] text-danger">
          이 폴더를 찾을 수 없어요. 외장 드라이브라면 연결해 주세요. 그동안은 앱
          안 모델을 쓰거나 받을 수 없어요. 다른 위치로 바꿀 수도 있어요.
        </p>
      )}
      {moving && (
        <div className="flex flex-col gap-1">
          <JobProgress job={moving} label="모델 옮기는 중" sizes={false} />
          <span className="text-[12px] text-meta">
            활동 → 프로세스에서 취소할 수 있어요. 취소하면 원래 위치를 그대로
            써요.
          </span>
        </div>
      )}
      {!moving && last?.status === "failed" && (
        <p className="m-0 text-[12px] text-warn">
          지난번 옮기기는 실패해서 원래 위치를 그대로 쓰고 있어요: {last.error}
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
            aria-label="새 저장 위치"
            placeholder="/Volumes/외장 드라이브/Argos 모델"
            value={path}
            onChange={(e) => setPath(e.target.value)}
          />
          <span className="text-[12px] text-meta">
            있는 폴더의 전체 경로를 적어 주세요. Finder에서 폴더를 고른 뒤 ⌥⌘C로
            경로를 복사해 붙여 넣을 수 있어요.
          </span>
          <span className="flex justify-end gap-2">
            <button
              type="button"
              className={btn.ghost}
              onClick={() => setEditing(false)}
            >
              취소
            </button>
            <button
              type="submit"
              className={btn.outline}
              disabled={busy || !path.trim()}
            >
              다음
            </button>
          </span>
        </form>
      )}
      <span className="text-[12px] text-meta">
        대화·라우터, 자료 검색, 음성 인식 모델이 모두 이 폴더에 저장돼요
        {data.size > 0 ? ` (지금 ${size(data.size)})` : ""}.
      </span>
      <ErrorText error={set.error} />
      <DownloadedModels open={tidying} onClose={() => setTidying(false)} />
      <Dialog
        open={asking !== undefined}
        onClose={() => setAsking(undefined)}
        title="받은 모델도 옮길까요?"
      >
        <p className="m-0 text-[13.5px] text-text-2">
          옮기면 모델({size(data.size)})을 새 위치에 복사하고 확인한 뒤 원래
          위치의 모델 파일을 지워요. 다른 파일은 건드리지 않고, 중간에 멈추면
          원래 위치를 그대로 써요.
        </p>
        <p className="m-0 mt-2 text-[13.5px] text-text-2">
          위치만 바꾸면 원래 파일은 그대로 남고, 새 위치에서 모델을 다시 받아야
          해요.
        </p>
        <div className="mt-6 flex flex-wrap justify-end gap-2">
          <button
            type="button"
            className={btn.ghost}
            onClick={() => setAsking(undefined)}
          >
            취소
          </button>
          <button
            type="button"
            className={btn.outline}
            onClick={() => {
              apply(asking ?? null, false);
              setAsking(undefined);
            }}
          >
            위치만 바꾸기
          </button>
          <button
            type="button"
            className={btn.cta}
            onClick={() => {
              apply(asking ?? null, true);
              setAsking(undefined);
            }}
          >
            옮기기
          </button>
        </div>
      </Dialog>
    </div>
  );
}
