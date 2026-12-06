import {
  type LogEntry,
  useCancelJob,
  useEventLog,
  useJobs,
  useUndo,
} from "../api";
import { UndoIcon } from "../icons";
import { btn, Chip, card, Empty, ErrorText, formatTime } from "../ui";

const KIND = {
  "object.created": "만듦",
  "object.updated": "고침",
  "object.deleted": "지움",
} as Record<string, string>;

const OBJECT = {
  space: "영역",
  task: "할 일",
  event: "일정",
  memory: "기억",
  message: "메시지",
  bot: "봇",
  approval: "승인",
  app_setting: "설정",
} as Record<string, string>;

const JOB_STATUS = {
  running: "실행 중",
  done: "끝남",
  failed: "실패",
  cancelled: "취소됨",
} as const;

function title(entry: LogEntry): string {
  const state = entry.after_json ?? entry.before_json ?? {};
  const name = state.title ?? state.name ?? state.key;
  return typeof name === "string" ? name : entry.object_id;
}

function actor(value: string): string {
  if (value === "user") return "나";
  if (value === "system") return "Argos";
  return value.replace(/^agent:/, "");
}

/** Process manager (JobSupervisor) and the audit / undo ledger (event_log). */
export function ActivityPage() {
  const jobs = useJobs();
  const log = useEventLog();
  const undo = useUndo();
  const cancel = useCancelJob();

  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-10 py-10 max-md:px-4 max-md:py-6">
      <h1 className="m-0 text-[28px] font-light tracking-[-0.02em] text-ink">
        활동/프로세스
      </h1>

      <section
        className={`${card} flex flex-col gap-3 p-5`}
        aria-labelledby="jobs"
      >
        <h2 id="jobs" className="m-0 text-[15px] font-medium text-ink">
          프로세스
        </h2>
        <ErrorText error={jobs.error ?? cancel.error} />
        {jobs.data?.length === 0 && <Empty>실행 중인 작업이 없어요.</Empty>}
        <ul className="m-0 flex list-none flex-col gap-1 p-0">
          {jobs.data?.map((job) => (
            <li
              key={job.id}
              className="flex min-h-9 items-center gap-2 text-[13.5px]"
            >
              <Chip>{JOB_STATUS[job.status]}</Chip>
              <span className="truncate">{job.name}</span>
              <span className="text-[12px] text-meta">{job.kind}</span>
              {job.error && (
                <span className="truncate text-[12.5px] text-danger">
                  {job.error}
                </span>
              )}
              <span className="ml-auto font-mono text-[11.5px] text-meta">
                {formatTime(job.started_at)}
              </span>
              {job.status === "running" && (
                <button
                  type="button"
                  className={btn.ghost}
                  disabled={cancel.isPending}
                  onClick={() => cancel.mutate(job.id)}
                >
                  취소
                </button>
              )}
            </li>
          ))}
        </ul>
      </section>

      <section
        className={`${card} flex flex-col gap-3 p-5`}
        aria-labelledby="log"
      >
        <h2 id="log" className="m-0 text-[15px] font-medium text-ink">
          활동 기록
        </h2>
        <ErrorText error={log.error ?? undo.error} />
        {log.data?.length === 0 && <Empty>아직 기록이 없어요.</Empty>}
        <ul className="m-0 flex list-none flex-col p-0">
          {log.data?.map((entry) => (
            <li
              key={entry.id}
              className="flex min-h-10 items-center gap-2 border-b border-line-soft text-[13.5px] last:border-b-0"
            >
              <span className="w-8 shrink-0 text-[12px] text-meta">
                {KIND[entry.kind] ?? entry.kind}
              </span>
              <Chip>{OBJECT[entry.object_type] ?? entry.object_type}</Chip>
              <span
                className={`truncate ${entry.undone_at ? "text-meta line-through" : ""}`}
              >
                {title(entry)}
              </span>
              <span className="shrink-0 text-[12px] text-meta">
                {actor(entry.actor)}
              </span>
              <span className="ml-auto shrink-0 font-mono text-[11.5px] text-meta">
                {formatTime(entry.created_at)}
              </span>
              {entry.undone_at ? (
                <span className="w-[88px] shrink-0 text-center text-[12px] text-meta">
                  되돌림
                </span>
              ) : (
                <button
                  type="button"
                  className={`${btn.ghost} w-[88px] justify-center`}
                  disabled={undo.isPending}
                  onClick={() => undo.mutate(entry)}
                >
                  <UndoIcon size={14} />
                  되돌리기
                </button>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
