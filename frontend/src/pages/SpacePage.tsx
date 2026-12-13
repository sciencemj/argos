import { type FormEvent, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import {
  type CalendarEvent,
  type Memory,
  type Space,
  type Task,
  useCreateEvent,
  useCreateMemory,
  useCreateTask,
  useDeleteEvent,
  useDeleteMemory,
  useDeleteTask,
  useEvents,
  useMemories,
  useSpaces,
  useTasks,
  useUpdateTask,
} from "../api";
import { SpaceChat } from "../chat";
import { DraftOpener, DraftPanel } from "../DraftPanel";
import { CloseIcon, SettingsIcon } from "../icons";
import { isExpired, MemoryRow } from "../memories";
import { SpaceSettingsDialog } from "../spaceDialogs";
import {
  btn,
  Chip,
  Count,
  card,
  Empty,
  ErrorText,
  field,
  formatTime,
  Skeleton,
  TaskCheck,
} from "../ui";
import { KnowledgeTab } from "./KnowledgeTab";

const STATUS_LABEL = {
  todo: "대기",
  in_progress: "진행",
  review: "검토",
  done: "완료",
} as const;
const NEXT_STATUS = {
  todo: "in_progress",
  in_progress: "review",
  review: "done",
  done: "todo",
} as const;

const TABS = [
  ["chat", "채팅"],
  ["tasks", "할 일"],
  ["events", "일정"],
  ["memories", "기억"],
  ["knowledge", "자료"],
] as const;
type Tab = (typeof TABS)[number][0];

const panel = `${card} flex flex-col gap-3 p-5`;
// Form fields sized by the row (the shared field class is full width).
const inline = field.replace("w-full ", "");

/** "2026-12-07" + "14:00" in the viewer's timezone, as an ISO time with offset. */
function localIso(day: string, time: string): string {
  return new Date(`${day}T${time}`).toISOString();
}

function nextDay(day: string): string {
  const d = new Date(`${day}T12:00:00`);
  d.setDate(d.getDate() + 1);
  return d.toLocaleDateString("sv-SE"); // YYYY-MM-DD
}

function DeleteButton({
  label,
  onClick,
}: {
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      className={btn.icon}
      onClick={onClick}
    >
      <CloseIcon size={14} />
    </button>
  );
}

/** Click to rename; Enter or blur saves, Escape cancels. */
function TaskTitle({
  task,
  className = "",
}: {
  task: Task;
  className?: string;
}) {
  const update = useUpdateTask();
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(task.title);
  const save = () => {
    setEditing(false);
    if (title.trim() && title.trim() !== task.title)
      update.mutate({ id: task.id, title: title.trim() });
    else setTitle(task.title);
  };
  return editing ? (
    <input
      aria-label="할 일 제목"
      className={`${inline} h-8 min-w-0 flex-1`}
      value={title}
      // biome-ignore lint/a11y/noAutofocus: editing starts on the user's click
      autoFocus
      onChange={(e) => setTitle(e.target.value)}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.nativeEvent.isComposing) return;
        if (e.key === "Enter") save();
        if (e.key === "Escape") {
          setTitle(task.title);
          setEditing(false);
        }
      }}
    />
  ) : (
    <button
      type="button"
      title="눌러서 제목 고치기"
      className={`min-w-0 flex-1 cursor-text border-0 bg-transparent p-0 text-left text-[13.5px] ${
        task.status === "done" ? "text-meta line-through" : "text-text"
      } ${className}`}
      onClick={() => setEditing(true)}
    >
      {task.title}
    </button>
  );
}

function DueBadge({ task }: { task: Task }) {
  if (!task.due_at) return null;
  const late = task.status !== "done" && new Date(task.due_at) < new Date();
  return (
    <span
      className={`font-mono text-[11.5px] whitespace-nowrap ${
        late ? "rounded-full bg-danger-bg px-1.5 text-danger" : "text-meta"
      }`}
    >
      {late && "지남 · "}
      {formatTime(task.due_at)}
    </span>
  );
}

const WAITING: Record<Task["waiting_on"], string | null> = {
  none: null,
  user: "내 결정 대기",
  bot: "봇 작업 중",
};

/** Who acts next on a delegated task, and a way back to where it was asked. */
function Delegation({ task }: { task: Task }) {
  const label = WAITING[task.waiting_on];
  const linked = task.artifact_step_id ?? task.source_message_id;
  if (!label && !linked) return null;
  return (
    <>
      {label && (
        <span
          className={`rounded-full px-1.5 text-[11.5px] font-medium whitespace-nowrap ${
            task.waiting_on === "user"
              ? "bg-danger-bg text-danger"
              : "bg-inset text-text-2"
          }`}
        >
          {label}
        </span>
      )}
      {linked && (
        <Link
          to={`/s/${task.space_id}?tab=chat`}
          className="forward-link text-[11.5px] whitespace-nowrap text-text-3 hover:text-ink"
        >
          {task.artifact_step_id ? "초안 보기" : "대화 보기"}
          <span className="inline-block" aria-hidden="true">
            →
          </span>
        </Link>
      )}
    </>
  );
}

function TaskItem({ task }: { task: Task }) {
  const update = useUpdateTask();
  const remove = useDeleteTask();
  return (
    <li className="flex min-h-10 flex-wrap items-center gap-2 border-b border-line-soft text-[13.5px] last:border-b-0">
      <TaskCheck
        title={task.title}
        checked={task.status === "done"}
        onChange={() =>
          update.mutate({
            id: task.id,
            status: task.status === "done" ? "todo" : "done",
          })
        }
      />
      <button
        type="button"
        title="눌러서 상태 바꾸기"
        className="cursor-pointer border-0 bg-transparent p-0"
        onClick={() =>
          update.mutate({ id: task.id, status: NEXT_STATUS[task.status] })
        }
      >
        <Chip>{STATUS_LABEL[task.status]}</Chip>
      </button>
      <TaskTitle task={task} className="truncate" />
      <Delegation task={task} />
      <DueBadge task={task} />
      <DeleteButton
        label={`${task.title} 지우기`}
        onClick={() => remove.mutate(task.id)}
      />
      <ErrorText error={update.error ?? remove.error} />
    </li>
  );
}

const STATUSES = Object.keys(STATUS_LABEL) as Task["status"][];
const DOT: Record<Task["status"], string> = {
  todo: "bg-step-2",
  in_progress: "bg-cta",
  review: "bg-step-4",
  done: "bg-step-5",
};

function BoardCard({ task }: { task: Task }) {
  const update = useUpdateTask();
  const remove = useDeleteTask();
  const at = STATUSES.indexOf(task.status);
  const move = (to: number) =>
    update.mutate({ id: task.id, status: STATUSES[to] });
  return (
    <li
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData("text/x-argos-task", task.id);
        e.dataTransfer.effectAllowed = "move";
      }}
      className="lift-card flex cursor-grab flex-col gap-1.5 rounded-2xl border border-line-soft bg-card p-3 shadow-sm active:cursor-grabbing"
    >
      <div className="flex items-start gap-1">
        <TaskTitle task={task} className="break-words" />
        <DeleteButton
          label={`${task.title} 지우기`}
          onClick={() => remove.mutate(task.id)}
        />
      </div>
      <div className="flex flex-wrap items-center gap-1">
        <Delegation task={task} />
        <DueBadge task={task} />
        {/* Keyboard and touch: drag has no equivalent there. */}
        <span className="ml-auto flex gap-0.5">
          {at > 0 && (
            <button
              type="button"
              className={btn.icon}
              aria-label={`${task.title} ${STATUS_LABEL[STATUSES[at - 1]]}(으)로`}
              onClick={() => move(at - 1)}
            >
              ←
            </button>
          )}
          {at < STATUSES.length - 1 && (
            <button
              type="button"
              className={btn.icon}
              aria-label={`${task.title} ${STATUS_LABEL[STATUSES[at + 1]]}(으)로`}
              onClick={() => move(at + 1)}
            >
              →
            </button>
          )}
        </span>
      </div>
      <ErrorText error={update.error ?? remove.error} />
    </li>
  );
}

function Board({ tasks }: { tasks: Task[] }) {
  const update = useUpdateTask();
  const [over, setOver] = useState<Task["status"] | null>(null);
  return (
    <div className="content-in grid grid-cols-4 gap-3 max-lg:grid-cols-2 max-sm:grid-cols-1">
      {STATUSES.map((status) => {
        const list = tasks.filter((t) => t.status === status);
        return (
          <section
            key={status}
            aria-label={`${STATUS_LABEL[status]} 열`}
            onDragOver={(e) => {
              if (!e.dataTransfer.types.includes("text/x-argos-task")) return;
              e.preventDefault();
              setOver(status);
            }}
            onDragLeave={() => setOver(null)}
            onDrop={(e) => {
              e.preventDefault();
              setOver(null);
              const id = e.dataTransfer.getData("text/x-argos-task");
              const task = tasks.find((t) => t.id === id);
              if (task && task.status !== status) update.mutate({ id, status });
            }}
            className={`flex min-h-32 flex-col gap-2 rounded-2xl p-2 transition-colors motion-reduce:transition-none ${
              over === status ? "bg-inset ring-2 ring-cta/40" : "bg-inset/60"
            }`}
          >
            <h3 className="m-0 flex items-center gap-2 px-1 text-[12.5px] font-medium text-text-2">
              <span className={`size-2 rounded-full ${DOT[status]}`} />
              {STATUS_LABEL[status]}
              <span className="font-mono text-meta">
                <Count value={list.length} />
              </span>
            </h3>
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {list.map((t) => (
                <BoardCard key={t.id} task={t} />
              ))}
            </ul>
          </section>
        );
      })}
      <ErrorText error={update.error} />
    </div>
  );
}

function TasksTab({ space }: { space: Space }) {
  const { data: tasks = [], isPending } = useTasks(space.id);
  const [params, setParams] = useSearchParams();
  const board = params.get("view") === "board";
  const create = useCreateTask();
  const [title, setTitle] = useState("");
  const [day, setDay] = useState("");
  const [time, setTime] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    const due = day ? localIso(day, time || "23:59") : null;
    create.mutate(
      { space_id: space.id, title: title.trim(), due_at: due },
      {
        onSuccess: () => {
          setTitle("");
          setDay("");
          setTime("");
        },
      },
    );
  };
  const open = tasks.filter((t) => t.status !== "done");
  const done = tasks.filter((t) => t.status === "done");
  return (
    <section aria-label="할 일" className={panel}>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <input
          aria-label="새 할 일"
          className={`${inline} min-w-[200px] flex-1`}
          placeholder="새 할 일"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
        <input
          type="date"
          aria-label="마감 날짜"
          className={`${inline} w-[150px]`}
          value={day}
          onChange={(e) => setDay(e.target.value)}
        />
        <input
          type="time"
          aria-label="마감 시각"
          className={`${inline} w-[110px]`}
          value={time}
          onChange={(e) => setTime(e.target.value)}
        />
        <button
          type="submit"
          className={btn.cta}
          disabled={!title.trim() || create.isPending}
        >
          추가
        </button>
      </form>
      <ErrorText error={create.error} />
      <fieldset aria-label="보기" className="m-0 flex gap-1 border-0 p-0">
        {(
          [
            [false, "목록"],
            [true, "보드"],
          ] as const
        ).map(([isBoard, name]) => (
          <button
            key={name}
            type="button"
            aria-pressed={board === isBoard}
            className={
              board === isBoard ? `${btn.outline} bg-inset text-ink` : btn.ghost
            }
            onClick={() => {
              const next = new URLSearchParams(params);
              if (isBoard) next.set("view", "board");
              else next.delete("view");
              setParams(next, { replace: true });
            }}
          >
            {name}
          </button>
        ))}
      </fieldset>
      {isPending ? (
        <Skeleton />
      ) : board ? (
        <Board tasks={tasks} />
      ) : tasks.length === 0 ? (
        <Empty>아직 할 일이 없어요.</Empty>
      ) : (
        <ul className="content-in m-0 flex list-none flex-col p-0">
          {[...open, ...done].map((t) => (
            <TaskItem key={t.id} task={t} />
          ))}
        </ul>
      )}
    </section>
  );
}

function eventWhen(e: CalendarEvent): string {
  if (e.starts_at) return formatTime(e.starts_at);
  return `${e.start_date} 종일`;
}

function EventsTab({ space }: { space: Space }) {
  const { data: events = [], isPending } = useEvents(space.id);
  const create = useCreateEvent();
  const remove = useDeleteEvent();
  const [title, setTitle] = useState("");
  const [day, setDay] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim() || !day) return;
    const base = { space_id: space.id, title: title.trim() };
    const body = start
      ? {
          ...base,
          starts_at: localIso(day, start),
          ends_at: end ? localIso(day, end) : null,
        }
      : { ...base, start_date: day, end_date: nextDay(day) };
    create.mutate(body, {
      onSuccess: () => {
        setTitle("");
        setStart("");
        setEnd("");
      },
    });
  };
  const today = new Date().toLocaleDateString("sv-SE");
  const dayOf = (e: CalendarEvent) =>
    e.start_date ??
    (e.starts_at ? new Date(e.starts_at).toLocaleDateString("sv-SE") : "");
  const upcoming = events.filter((e) => e.rrule || dayOf(e) >= today);
  const past = events.filter((e) => !upcoming.includes(e)).reverse();
  const row = (e: CalendarEvent) => (
    <li
      key={e.id}
      className="flex min-h-10 items-center gap-2 border-b border-line-soft text-[13.5px] last:border-b-0"
    >
      <span className="w-[120px] shrink-0 font-mono text-[11.5px] text-meta">
        {eventWhen(e)}
      </span>
      <span className="min-w-0 flex-1 truncate">{e.title}</span>
      {e.rrule && <Chip>반복</Chip>}
      {!e.starts_at && <Chip>종일</Chip>}
      <DeleteButton
        label={`${e.title} 지우기`}
        onClick={() => remove.mutate(e.id)}
      />
    </li>
  );
  return (
    <section aria-label="일정" className={panel}>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <input
          aria-label="새 일정"
          className={`${inline} min-w-[200px] flex-1`}
          placeholder="새 일정"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
        <input
          type="date"
          aria-label="일정 날짜"
          className={`${inline} w-[150px]`}
          value={day}
          onChange={(e) => setDay(e.target.value)}
          required
        />
        <input
          type="time"
          aria-label="시작 시각"
          className={`${inline} w-[110px]`}
          value={start}
          onChange={(e) => setStart(e.target.value)}
        />
        <input
          type="time"
          aria-label="끝 시각"
          className={`${inline} w-[110px]`}
          value={end}
          disabled={!start}
          onChange={(e) => setEnd(e.target.value)}
        />
        <button
          type="submit"
          className={btn.cta}
          disabled={!title.trim() || !day || create.isPending}
        >
          추가
        </button>
      </form>
      <p className="m-0 text-[12px] text-meta">
        시각을 비우면 종일 일정이에요.
      </p>
      <ErrorText error={create.error ?? remove.error} />
      {isPending ? (
        <Skeleton />
      ) : events.length === 0 ? (
        <Empty>아직 일정이 없어요.</Empty>
      ) : (
        <>
          {upcoming.length === 0 ? (
            <Empty>다가오는 일정이 없어요.</Empty>
          ) : (
            <ul className="content-in m-0 flex list-none flex-col p-0">
              {upcoming.map(row)}
            </ul>
          )}
          {past.length > 0 && (
            <details className="text-[13px] text-text-2">
              <summary className="cursor-pointer text-meta">
                지난 일정 {past.length}개
              </summary>
              <ul className="m-0 mt-2 flex list-none flex-col p-0">
                {past.map(row)}
              </ul>
            </details>
          )}
        </>
      )}
    </section>
  );
}

function MemoriesTab({ space }: { space: Space }) {
  const { data: all = [], isPending } = useMemories(space.id, "all");
  const create = useCreateMemory();
  const remove = useDeleteMemory();
  const [content, setContent] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!content.trim()) return;
    create.mutate(
      { content: content.trim(), space_id: space.id },
      { onSuccess: () => setContent("") },
    );
  };
  // A corrected memory lives on only in the activity log: its correction is listed.
  const current = all.filter((m) => !m.superseded_by_id);
  const pending = current.filter((m) => m.status === "pending");
  const inUse = current.filter((m) => m.status === "active" && !isExpired(m));
  const off = current.filter(
    (m) => m.status === "retracted" || (m.status === "active" && isExpired(m)),
  );
  const row = (m: Memory) => (
    <MemoryRow
      key={m.id}
      memory={m}
      extra={
        <DeleteButton label="기억 지우기" onClick={() => remove.mutate(m.id)} />
      }
    />
  );
  const list = "m-0 flex list-none flex-col p-0";
  return (
    <section aria-label="기억" className={panel}>
      <form onSubmit={submit} className="flex items-end gap-3">
        <input
          aria-label="새 기억"
          className={`${inline} min-w-0 flex-1`}
          placeholder="이 스페이스에서 기억할 것"
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
        <button
          type="submit"
          className={btn.cta}
          disabled={!content.trim() || create.isPending}
        >
          저장
        </button>
      </form>
      <ErrorText error={create.error ?? remove.error} />
      {isPending ? (
        <Skeleton />
      ) : current.length === 0 ? (
        <Empty>
          아직 기억이 없어요. 에이전트도 대화 중에 여기 기억을 남겨요.
        </Empty>
      ) : (
        <>
          {pending.length > 0 && (
            <section aria-label="확인 대기" className="flex flex-col gap-1">
              <h3 className="m-0 text-[12.5px] font-medium text-text-2">
                확인 대기 {pending.length} · 에이전트가 짐작한 기억은 확인해야
                쓰여요
              </h3>
              <ul className={list}>{pending.map(row)}</ul>
            </section>
          )}
          {inUse.length > 0 && <ul className={list}>{inUse.map(row)}</ul>}
          {off.length > 0 && (
            <details>
              <summary className="cursor-pointer text-[12.5px] text-text-3">
                사용 중지·만료 {off.length}
              </summary>
              <ul className={list}>{off.map(row)}</ul>
            </details>
          )}
        </>
      )}
    </section>
  );
}

export function SpacePage() {
  const { spaceId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const { data: spaces, isPending } = useSpaces();
  const space = spaces?.find((s) => s.id === spaceId);
  const tab = (TABS.find(([id]) => id === params.get("tab"))?.[0] ??
    "chat") as Tab;
  const [settings, setSettings] = useState(false);
  // 초안 나란히 보기: ?draft=<id> on the chat tab; on a phone one of the two at a time.
  const draftId = tab === "chat" ? params.get("draft") : null;
  const [mobileView, setMobileView] = useState<"chat" | "draft">("draft");
  const openDraft = (id: string) => {
    setMobileView("draft");
    setParams({ draft: id }, { replace: true });
  };

  if (!space)
    return (
      <div className="mx-auto max-w-[960px] px-10 py-10 max-md:px-4">
        {isPending ? <Skeleton /> : <Empty>이 영역을 찾을 수 없어요.</Empty>}
      </div>
    );

  return (
    <div
      className={`mx-auto flex min-h-full w-full ${draftId ? "max-w-[1440px]" : "max-w-[960px]"} flex-col gap-6 px-10 pt-10 max-md:px-4 max-md:pt-6 ${
        tab === "chat" ? "" : "pb-10 max-md:pb-6" // the chat's composer sits on the bottom edge
      }`}
    >
      <div className="flex items-center gap-3">
        <h1 className="m-0 min-w-0 truncate text-[28px] font-light tracking-[-0.02em] text-ink">
          <span className="text-hash">#</span> {space.name}
        </h1>
        {space.private && <Chip>비공개</Chip>}
        <button
          type="button"
          aria-label="스페이스 설정"
          title="이름 바꾸기 · 비공개 · 삭제"
          className={`${btn.icon} ml-auto`}
          onClick={() => setSettings(true)}
        >
          <SettingsIcon />
        </button>
        <SpaceSettingsDialog
          space={space}
          open={settings}
          onClose={() => setSettings(false)}
        />
      </div>
      <div
        role="tablist"
        aria-label="스페이스 보기"
        className="flex gap-1 overflow-x-auto"
      >
        {TABS.map(([id, name]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={
              tab === id ? `${btn.outline} bg-inset text-ink` : btn.ghost
            }
            onClick={() =>
              setParams(id === "chat" ? {} : { tab: id }, { replace: true })
            }
          >
            {name}
          </button>
        ))}
      </div>
      {tab === "chat" && (
        <DraftOpener.Provider value={openDraft}>
          {draftId ? (
            <>
              <div
                role="tablist"
                aria-label="대화와 초안"
                className="flex gap-1 md:hidden"
              >
                {(
                  [
                    ["chat", "대화"],
                    ["draft", "초안"],
                  ] as const
                ).map(([id, name]) => (
                  <button
                    key={id}
                    type="button"
                    role="tab"
                    aria-selected={mobileView === id}
                    className={
                      mobileView === id
                        ? `${btn.outline} bg-inset text-ink`
                        : btn.ghost
                    }
                    onClick={() => setMobileView(id)}
                  >
                    {name}
                  </button>
                ))}
              </div>
              <div
                data-testid="draft-split"
                className="grid grow gap-8 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]"
              >
                <div
                  className={`flex min-w-0 flex-col ${mobileView === "draft" ? "max-md:hidden" : ""}`}
                >
                  <SpaceChat space={space} />
                </div>
                <aside
                  aria-label="초안 패널"
                  className={`min-w-0 self-start rounded-3xl border border-line-soft bg-card p-5 md:sticky md:top-4 md:max-h-[calc(100dvh-2rem)] md:overflow-y-auto max-md:p-4 ${mobileView === "chat" ? "max-md:hidden" : ""}`}
                >
                  <DraftPanel
                    draftId={draftId}
                    onClose={() => setParams({}, { replace: true })}
                  />
                </aside>
              </div>
            </>
          ) : (
            <SpaceChat space={space} />
          )}
        </DraftOpener.Provider>
      )}
      {tab === "tasks" && <TasksTab space={space} />}
      {tab === "events" && <EventsTab space={space} />}
      {tab === "memories" && <MemoriesTab space={space} />}
      {tab === "knowledge" && <KnowledgeTab space={space} />}
    </div>
  );
}
