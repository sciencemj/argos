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
import { t } from "../i18n";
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
  TabPanel,
  Tabs,
  usePageName,
} from "../ui";

const KIND = {
  "object.created": t("만듦", "Created"),
  "object.updated": t("고침", "Edited"),
  "object.deleted": t("지움", "Deleted"),
} as Record<string, string>;

const OBJECT = {
  space: t("스페이스", "Space"),
  task: t("할 일", "Task"),
  event: t("일정", "Event"),
  memory: t("기억", "Memory"),
  follow_up: t("후속 질문", "Follow-up"),
  message: t("메시지", "Message"),
  draft: t("초안", "Draft"),
  bot: t("봇", "Bot"),
  approval: t("승인", "Approval"),
  app_setting: t("설정", "Setting"),
  model_provider: t("모델 연결", "Model connection"),
  budget_policy: t("예산", "Budget"),
  dream_suggestion: t("제안", "Suggestion"),
  knowledge_doc: t("자료", "File"),
  knowledge_source: t("자료 폴더", "Folder"),
} as Record<string, string>;

const JOB_STATUS = {
  running: t("실행 중", "Running"),
  done: t("끝남", "Done"),
  failed: t("실패", "Failed"),
  cancelled: t("취소됨", "Canceled"),
} as const;

const JOB_KIND = {
  agent: t("에이전트", "Agent"),
  timer: t("타이머", "Timer"),
  dreaming: t("제안 만들기", "Suggestions"),
  indexing: t("지식 색인", "Indexing"),
  backup: t("백업", "Backup"),
  sync: t("동기화", "Sync"),
  download: t("모델 받기", "Download"),
  move: t("모델 옮기기", "Move"),
  task: t("작업", "Job"),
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
  if (value === "user") return t("나", "You");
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
  if (fields.length === 0)
    return <Empty>{t("바뀐 내용이 없어요.", "Nothing changed.")}</Empty>;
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
  if (seconds < 60) return t(`${seconds}초`, `${seconds} sec`);
  if (seconds < 3600)
    return t(
      `${Math.floor(seconds / 60)}분 ${seconds % 60}초`,
      `${Math.floor(seconds / 60)} min ${seconds % 60} sec`,
    );
  return t(
    `${Math.floor(seconds / 3600)}시간 ${Math.floor((seconds % 3600) / 60)}분`,
    `${Math.floor(seconds / 3600)} hr ${Math.floor((seconds % 3600) / 60)} min`,
  );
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
    <section
      className="flex flex-col gap-4"
      aria-label={t("프로세스", "Processes")}
    >
      <div className="flex flex-wrap gap-1">
        {(
          [
            ["all", t("전체", "All")],
            ["running", t("실행 중", "Running")],
            ["finished", t("끝난 작업", "Finished")],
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
        list.length === 0 && (
          <Empty>{t("보여 줄 작업이 없어요.", "No processes to show.")}</Empty>
        )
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
                  {t("취소", "Cancel")}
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
                  {t(
                    `기록 ${job.log?.length}줄`,
                    `${job.log?.length} log ${job.log?.length === 1 ? "line" : "lines"}`,
                  )}{" "}
                  · {job.log?.[job.log.length - 1]}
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
            {t(
              `시스템 타이머 ${timers.length}개`,
              `${timers.length} system ${timers.length === 1 ? "timer" : "timers"}`,
            )}
          </summary>
          <ul className="m-0 mt-2 flex list-none flex-col gap-1.5 p-0">
            {timers.map((job) => (
              <li key={job.id} className="flex gap-3">
                <span className="flex-1 truncate">{job.name}</span>
                <span className="tabular-nums">
                  {t(
                    `${formatTime(job.started_at)}부터`,
                    `Since ${formatTime(job.started_at)}`,
                  )}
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
    <section
      className="flex flex-col gap-4"
      aria-label={t("변경 기록 · 되돌리기", "History · Undo")}
    >
      <div className="grid grid-cols-2 gap-4 max-md:grid-cols-1">
        <SelectMenu
          label={t("대상", "Type")}
          value={objectType}
          onChange={setObjectType}
          options={[
            { value: ALL, label: t("모든 대상", "All types") },
            ...Object.entries(OBJECT).map(([value, label]) => ({
              value,
              label,
            })),
          ]}
        />
        <SelectMenu
          label={t("누가", "Who")}
          value={actor}
          onChange={setActor}
          options={[
            { value: ALL, label: t("모두", "Everyone") },
            { value: "user", label: t("나", "You") },
            { value: "agent", label: t("에이전트", "Agents") },
            { value: "system", label: t("Argos(시스템)", "Argos (system)") },
          ]}
        />
      </div>
      <ErrorText error={log.error ?? undo.error} />
      {log.isPending && <Skeleton />}
      {log.isSuccess && entries.length === 0 && (
        <Empty>{t("아직 기록이 없어요.", "No history yet.")}</Empty>
      )}
      <ol className="content-in m-0 flex list-none flex-col p-0">
        {entries.map((entry) => (
          <li
            key={entry.id}
            className="border-b border-line-soft last:border-b-0"
          >
            {/* English words are longer: on a phone the title and Undo take a second line. */}
            <details className="group">
              <summary className="flex min-h-11 cursor-pointer list-none flex-wrap items-center gap-2 py-1.5 text-[13.5px]">
                <span
                  className={`${t("w-8", "w-12")} shrink-0 text-[12px] text-meta`}
                >
                  {KIND[entry.kind] ?? entry.kind}
                </span>
                <Chip>{OBJECT[entry.object_type] ?? entry.object_type}</Chip>
                <span
                  className={`min-w-0 flex-1 truncate ${entry.undone_at ? "text-meta line-through" : ""} ${t("", "max-md:order-1 max-md:min-w-3/5")}`}
                >
                  {title(entry)}
                </span>
                <span
                  className={`shrink-0 text-[12px] text-text-2 ${t("", "max-md:ml-auto")}`}
                >
                  {actorLabel(entry.actor)}
                </span>
                <span className="shrink-0 tabular-nums text-[12px] text-meta">
                  {formatTime(entry.created_at)}
                </span>
                {entry.undone_at ? (
                  <span
                    className={`w-[88px] shrink-0 text-center text-[12px] text-meta ${t("", "max-md:order-2")}`}
                  >
                    {t("되돌림", "Undone")}
                  </span>
                ) : (
                  <button
                    type="button"
                    className={`${btn.ghost} w-[88px] justify-center ${t("", "max-md:order-2")}`}
                    disabled={undo.isPending}
                    onClick={(e) => {
                      e.preventDefault(); // not a toggle of the details
                      undo.mutate(entry);
                    }}
                  >
                    <UndoIcon size={14} />
                    {t("되돌리기", "Undo")}
                  </button>
                )}
              </summary>
              <div className={`pb-3 ${t("pl-10", "pl-14")}`}>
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
          {log.isFetchingNextPage
            ? t("불러오는 중…", "Loading…")
            : t("더 보기", "Show more")}
        </button>
      )}
    </section>
  );
}

const TABS = [
  ["processes", t("프로세스", "Processes")],
  ["ledger", t("변경 기록 · 되돌리기", "History · Undo")],
] as const;

/** Process manager (JobSupervisor) and the audit / undo ledger (event_log). */
export function ActivityPage() {
  usePageName(t("활동", "Activity"));
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "ledger" ? "ledger" : "processes";
  return (
    <div className={`${page} gap-6 pb-10`}>
      <PageHeader title={t("활동", "Activity")} />
      <Tabs
        label={t("활동 보기", "Activity views")}
        value={tab}
        tabs={TABS}
        panel="activity-panel"
        onChange={(id) =>
          setParams(id === "processes" ? {} : { tab: id }, { replace: true })
        }
      />
      <TabPanel id="activity-panel" tab={tab}>
        {tab === "processes" ? <Processes /> : <Ledger />}
      </TabPanel>
    </div>
  );
}
