import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import {
  type Job,
  type LogEntry,
  useCancelJob,
  useEventLog,
  useJobs,
  useUndo,
} from "../api";
import { UndoIcon } from "../icons";
import {
  btn,
  Chip,
  Empty,
  ErrorText,
  formatTime,
  PageHeader,
  page,
  SelectMenu,
  Skeleton,
  segment,
  Tabs,
} from "../ui";

const KIND = {
  "object.created": "만듦",
  "object.updated": "고침",
  "object.deleted": "지움",
} as Record<string, string>;

const OBJECT = {
  space: "스페이스",
  task: "할 일",
  event: "일정",
  memory: "기억",
  follow_up: "후속 질문",
  message: "메시지",
  draft: "초안",
  bot: "봇",
  approval: "승인",
  app_setting: "설정",
  model_provider: "모델 연결",
  budget_policy: "예산",
  dream_suggestion: "제안",
  knowledge_doc: "자료",
  knowledge_source: "자료 폴더",
} as Record<string, string>;

const JOB_STATUS = {
  running: "실행 중",
  done: "끝남",
  failed: "실패",
  cancelled: "취소됨",
} as const;

const JOB_KIND = {
  agent: "에이전트",
  timer: "타이머",
  dreaming: "제안 만들기",
  indexing: "지식 색인",
  backup: "백업",
  sync: "동기화",
  download: "모델 받기",
} as Record<string, string>;

// Fields that change on every write and say nothing to the reader.
const HIDDEN = new Set(["updated_at", "created_at", "id"]);

function title(entry: LogEntry): string {
  const state = entry.after_json ?? entry.before_json ?? {};
  const payload = (state.payload_json ?? {}) as { title?: unknown };
  const name =
    state.title ??
    state.display_name ??
    state.name ??
    state.content ??
    state.body ??
    state.prompt ??
    (state.payload_json as { question?: unknown } | undefined)?.question ??
    payload.title ??
    state.key;
  return typeof name === "string" ? name : entry.object_id;
}

function actorLabel(value: string): string {
  if (value === "user") return "나";
  if (value === "system") return "Argos";
  return value.replace(/^agent:/, "");
}

function show(value: unknown): string {
  if (value === null || value === undefined) return "—";
  return typeof value === "string" ? value : JSON.stringify(value);
}

/** What the entry changed: field, before → after (only the fields that differ). */
function Diff({ entry }: { entry: LogEntry }) {
  const before = entry.before_json ?? {};
  const after = entry.after_json ?? {};
  const fields = [
    ...new Set([...Object.keys(before), ...Object.keys(after)]),
  ].filter((k) => !HIDDEN.has(k) && show(before[k]) !== show(after[k]));
  if (fields.length === 0) return <Empty>바뀐 내용이 없어요.</Empty>;
  return (
    <dl className="m-0 grid grid-cols-[minmax(80px,auto)_minmax(0,1fr)] gap-x-3 gap-y-1 text-[12px]">
      {fields.map((k) => (
        <div key={k} className="contents">
          <dt className="font-mono text-meta">{k}</dt>
          <dd className="m-0 min-w-0 break-all">
            {entry.before_json && (
              <span className="text-danger line-through">
                {show(before[k])}
              </span>
            )}
            {entry.before_json && entry.after_json && (
              <span className="text-meta"> → </span>
            )}
            {entry.after_json && (
              <span className="text-text">{show(after[k])}</span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function duration(job: Job, now: number): string {
  const end = job.finished_at ? new Date(job.finished_at).getTime() : now;
  const seconds = Math.max(
    0,
    Math.round((end - new Date(job.started_at).getTime()) / 1000),
  );
  if (seconds < 60) return `${seconds}초`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}분 ${seconds % 60}초`;
  return `${Math.floor(seconds / 3600)}시간 ${Math.floor((seconds % 3600) / 60)}분`;
}

/** Re-renders every second while something runs (live durations). */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}

type JobFilter = "all" | "running" | "finished";

function Processes() {
  const jobs = useJobs();
  const cancel = useCancelJob();
  const [filter, setFilter] = useState<JobFilter>("all");
  const all = jobs.data ?? [];
  // Argos' own clocks (reminders, unloading an idle model) always run: they are not work.
  const timers = all.filter(
    (j) => j.kind === "timer" && j.status === "running",
  );
  const list = all.filter(
    (j) =>
      !timers.includes(j) &&
      (filter === "all" || (filter === "running") === (j.status === "running")),
  );
  const now = useNow(list.some((j) => j.status === "running"));
  return (
    <section className="flex flex-col gap-4" aria-label="프로세스">
      <div className="flex flex-wrap gap-1">
        {(
          [
            ["all", "전체"],
            ["running", "실행 중"],
            ["finished", "끝난 작업"],
          ] as const
        ).map(([value, name]) => (
          <button
            key={value}
            type="button"
            aria-pressed={filter === value}
            className={segment(filter === value)}
            onClick={() => setFilter(value)}
          >
            {name}
          </button>
        ))}
      </div>
      <ErrorText error={jobs.error ?? cancel.error} />
      {jobs.isPending ? (
        <Skeleton />
      ) : (
        list.length === 0 && <Empty>보여 줄 작업이 없어요.</Empty>
      )}
      <ul className="content-in m-0 flex list-none flex-col p-0">
        {list.map((job) => (
          <li
            key={job.id}
            className="flex flex-col gap-1.5 border-b border-line-soft py-2.5 text-[13.5px] last:border-b-0"
          >
            <div className="flex min-h-9 flex-wrap items-center gap-2">
              <Chip>{JOB_STATUS[job.status]}</Chip>
              <span className="min-w-0 truncate text-ink">{job.name}</span>
              <span className="text-[12px] text-meta">
                {JOB_KIND[job.kind] ?? job.kind}
              </span>
              <span className="ml-auto tabular-nums text-[12px] text-meta">
                {formatTime(job.started_at)} · {duration(job, now)}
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
            </div>
            {job.error && (
              <p className="m-0 text-[12px] break-all text-danger">
                {job.error}
              </p>
            )}
            {(job.log?.length ?? 0) > 0 && (
              <details className="text-[12px] text-text-2">
                <summary className="cursor-pointer text-meta">
                  기록 {job.log?.length}줄 · {job.log?.[job.log.length - 1]}
                </summary>
                <ol className="m-0 mt-1.5 flex list-none flex-col gap-0.5 p-0 font-mono text-[12px]">
                  {job.log?.map((line, i) => (
                    // biome-ignore lint/suspicious/noArrayIndexKey: log lines repeat
                    <li key={i}>{line}</li>
                  ))}
                </ol>
              </details>
            )}
          </li>
        ))}
      </ul>
      {timers.length > 0 && (
        <details className="text-[12px] text-meta">
          <summary className="cursor-pointer transition-colors hover:text-ink">
            시스템 타이머 {timers.length}개
          </summary>
          <ul className="m-0 mt-2 flex list-none flex-col gap-1.5 p-0">
            {timers.map((job) => (
              <li key={job.id} className="flex gap-3">
                <span className="flex-1 truncate">{job.name}</span>
                <span className="tabular-nums">
                  {formatTime(job.started_at)}부터
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

const ALL = "all";

function Ledger() {
  const [objectType, setObjectType] = useState(ALL);
  const [actor, setActor] = useState(ALL);
  const log = useEventLog(
    objectType === ALL ? undefined : objectType,
    actor === ALL ? undefined : actor,
  );
  const undo = useUndo();
  const entries = log.data?.pages.flat() ?? [];
  return (
    <section className="flex flex-col gap-4" aria-label="감사 · 되돌리기 원장">
      <div className="grid grid-cols-2 gap-4 max-md:grid-cols-1">
        <SelectMenu
          label="대상"
          value={objectType}
          onChange={setObjectType}
          options={[
            { value: ALL, label: "모든 대상" },
            ...Object.entries(OBJECT).map(([value, label]) => ({
              value,
              label,
            })),
          ]}
        />
        <SelectMenu
          label="누가"
          value={actor}
          onChange={setActor}
          options={[
            { value: ALL, label: "모두" },
            { value: "user", label: "나" },
            { value: "agent", label: "에이전트" },
            { value: "system", label: "Argos(시스템)" },
          ]}
        />
      </div>
      <ErrorText error={log.error ?? undo.error} />
      {log.isPending && <Skeleton />}
      {log.isSuccess && entries.length === 0 && (
        <Empty>아직 기록이 없어요.</Empty>
      )}
      <ol className="content-in m-0 flex list-none flex-col p-0">
        {entries.map((entry) => (
          <li
            key={entry.id}
            className="border-b border-line-soft last:border-b-0"
          >
            <details className="group">
              <summary className="flex min-h-11 cursor-pointer list-none flex-wrap items-center gap-2 py-1.5 text-[13.5px]">
                <span className="w-8 shrink-0 text-[12px] text-meta">
                  {KIND[entry.kind] ?? entry.kind}
                </span>
                <Chip>{OBJECT[entry.object_type] ?? entry.object_type}</Chip>
                <span
                  className={`min-w-0 flex-1 truncate ${entry.undone_at ? "text-meta line-through" : ""}`}
                >
                  {title(entry)}
                </span>
                <span className="shrink-0 text-[12px] text-text-2">
                  {actorLabel(entry.actor)}
                </span>
                <span className="shrink-0 tabular-nums text-[12px] text-meta">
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
                    onClick={(e) => {
                      e.preventDefault(); // not a toggle of the details
                      undo.mutate(entry);
                    }}
                  >
                    <UndoIcon size={14} />
                    되돌리기
                  </button>
                )}
              </summary>
              <div className="pb-3 pl-10">
                <Diff entry={entry} />
              </div>
            </details>
          </li>
        ))}
      </ol>
      {log.hasNextPage && (
        <button
          type="button"
          className={`${btn.outline} self-center`}
          disabled={log.isFetchingNextPage}
          onClick={() => log.fetchNextPage()}
        >
          {log.isFetchingNextPage ? "불러오는 중…" : "더 보기"}
        </button>
      )}
    </section>
  );
}

const TABS = [
  ["processes", "프로세스"],
  ["ledger", "감사 · 되돌리기 원장"],
] as const;

/** Process manager (JobSupervisor) and the audit / undo ledger (event_log). */
export function ActivityPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "ledger" ? "ledger" : "processes";
  return (
    <div className={`${page} gap-6 pb-10`}>
      <PageHeader title="활동/프로세스" />
      <Tabs
        label="활동 보기"
        value={tab}
        tabs={TABS}
        onChange={(id) =>
          setParams(id === "processes" ? {} : { tab: id }, { replace: true })
        }
      />
      {tab === "processes" ? <Processes /> : <Ledger />}
    </div>
  );
}
