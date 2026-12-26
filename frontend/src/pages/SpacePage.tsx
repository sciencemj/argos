import { type FormEvent, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import {
  type CalendarEvent,
  type Memory,
  type Space,
  type Task,
  useCreateMemory,
  useDeleteEvent,
  useDeleteMemory,
  useDeleteTask,
  useEvents,
  useFinishTask,
  useMemories,
  useSpaces,
  useTasks,
  useUpdateTask,
} from "../api";
import { SpaceChat } from "../chat";
import { DraftOpener, DraftPanel } from "../DraftPanel";
import {
  BoardIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CloseIcon,
  ListIcon,
  SettingsIcon,
} from "../icons";
import { isExpired, MemoryRow } from "../memories";
import { useFlip } from "../motion";
import { QuickAdd } from "../quickAdd";
import { SpaceSettingsDialog } from "../spaceDialogs";
import {
  btn,
  Chip,
  Count,
  DueLabel,
  Empty,
  ErrorText,
  field,
  PageHeader,
  page,
  Skeleton,
  Tabs,
  TaskCheck,
} from "../ui";
import {
  DUE_GROUPS,
  daysUntil,
  dueGroup,
  formatClock,
  formatDay,
} from "../when";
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

const panel = "flex flex-col gap-4";
const list = "m-0 flex list-none flex-col p-0";
const groupTitle = "m-0 mb-1 text-[12px] font-medium text-text-3";
// Form fields sized by the row (the shared field class is full width).
const inline = field.replace("w-full ", "");

function DeleteButton({
  label,
  onClick,
  outside,
}: {
  label: string;
  onClick: () => void;
  /** In the page's side margin, so the row's last column keeps the right edge. */
  outside?: boolean;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      className={`${btn.icon} row-tools ${outside ? "md:-mr-9 md:-ml-2" : ""}`}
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
          className={`rounded-full px-1.5 text-[12px] font-medium whitespace-nowrap ${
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
          to={`/s/${task.space_id}${task.source_message_id ? `?m=${task.source_message_id}` : ""}`}
          className="forward-link text-[12px] whitespace-nowrap text-text-3 hover:text-ink"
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

function TaskItem({
  task,
  onFinish,
}: {
  task: Task;
  onFinish: (task: Task) => void;
}) {
  const update = useUpdateTask();
  const remove = useDeleteTask();
  const done = task.status === "done";
  return (
    <li
      data-flip={task.id}
      className="flex min-h-11 flex-wrap items-center gap-x-3 border-b border-line-soft text-[13.5px] last:border-b-0"
    >
      <TaskCheck
        title={task.title}
        status={task.status}
        onChange={() =>
          done ? update.mutate({ id: task.id, status: "todo" }) : onFinish(task)
        }
      />
      <TaskTitle task={task} className="truncate" />
      <Delegation task={task} />
      {!done && (
        <button
          type="button"
          title="눌러서 상태 바꾸기"
          className={`shrink-0 cursor-pointer text-[12px] text-text-2 hover:text-ink ${task.status === "todo" ? "row-tools" : ""}`}
          onClick={() =>
            update.mutate({ id: task.id, status: NEXT_STATUS[task.status] })
          }
        >
          {STATUS_LABEL[task.status]}
        </button>
      )}
      <DueLabel at={task.due_at} done={done} />
      <DeleteButton
        outside
        label={`${task.title} 지우기`}
        onClick={() => remove.mutate(task.id)}
      />
      <ErrorText error={update.error} />
    </li>
  );
}

const STATUSES = Object.keys(STATUS_LABEL) as Task["status"][];
const DOT: Record<Task["status"], string> = {
  todo: "bg-step-2",
  in_progress: "bg-step-3",
  review: "bg-step-4",
  done: "bg-step-5",
};

function BoardCard({
  task,
  dragged,
  onDrag,
}: {
  task: Task;
  dragged: boolean;
  onDrag: (id: string | null) => void;
}) {
  const update = useUpdateTask();
  const remove = useDeleteTask();
  const at = STATUSES.indexOf(task.status);
  const move = (to: number) =>
    update.mutate({ id: task.id, status: STATUSES[to] });
  return (
    <li
      data-flip={task.id}
      draggable
      onDragEnd={() => onDrag(null)}
      onDragStart={(e) => {
        onDrag(task.id);
        e.dataTransfer.setData("text/x-argos-task", task.id);
        e.dataTransfer.effectAllowed = "move";
      }}
      className={`lift-card flex cursor-grab flex-col gap-1.5 rounded-xl border border-line-soft bg-card p-3 active:cursor-grabbing ${dragged ? "opacity-40" : ""}`}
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
        <DueLabel at={task.due_at} done={task.status === "done"} />
        {/* Keyboard and touch: drag has no equivalent there. */}
        <span className="row-tools ml-auto flex gap-0.5">
          {at > 0 && (
            <button
              type="button"
              className={btn.icon}
              aria-label={`${task.title} ${STATUS_LABEL[STATUSES[at - 1]]}(으)로`}
              onClick={() => move(at - 1)}
            >
              <ChevronLeftIcon size={14} />
            </button>
          )}
          {at < STATUSES.length - 1 && (
            <button
              type="button"
              className={btn.icon}
              aria-label={`${task.title} ${STATUS_LABEL[STATUSES[at + 1]]}(으)로`}
              onClick={() => move(at + 1)}
            >
              <ChevronRightIcon size={14} />
            </button>
          )}
        </span>
      </div>
      <ErrorText error={update.error} />
    </li>
  );
}

function Board({ tasks }: { tasks: Task[] }) {
  const update = useUpdateTask();
  const [over, setOver] = useState<Task["status"] | null>(null);
  const [dragged, setDragged] = useState<string | null>(null);
  const root = useFlip<HTMLDivElement>();
  return (
    <div
      ref={root}
      className="content-in relative -mx-1.5 grid grid-cols-4 gap-3 max-lg:grid-cols-2 max-sm:grid-cols-1"
    >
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
            className={`flex min-h-32 flex-col gap-2 rounded-2xl p-1.5 transition-colors motion-reduce:transition-none ${
              over === status ? "bg-inset" : ""
            }`}
          >
            <h3 className="m-0 flex items-center gap-2 px-1 text-[12px] font-medium text-text-2">
              <span className={`size-2 rounded-full ${DOT[status]}`} />
              {STATUS_LABEL[status]}
              <span className="text-meta">
                <Count value={list.length} />
              </span>
            </h3>
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {list.map((t) => (
                <BoardCard
                  key={t.id}
                  task={t}
                  dragged={dragged === t.id}
                  onDrag={setDragged}
                />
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
  const finish = useFinishTask();
  const root = useFlip<HTMLDivElement>();
  // The row just ticked stays a moment, so the tick is seen before it leaves.
  const [ticked, setTicked] = useState<Task>();
  useEffect(() => {
    if (!ticked) return;
    const timer = setTimeout(() => setTicked(undefined), 650);
    return () => clearTimeout(timer);
  }, [ticked]);
  const onFinish = (task: Task) => {
    setTicked(task);
    finish(task);
  };
  const now = new Date();
  const open = tasks
    .filter((t) => t.status !== "done" || t.id === ticked?.id)
    .sort((a, b) => (a.due_at ?? "9").localeCompare(b.due_at ?? "9"));
  const done = tasks.filter((t) => t.status === "done" && t.id !== ticked?.id);
  const show = (isBoard: boolean) => {
    const next = new URLSearchParams(params);
    if (isBoard) next.set("view", "board");
    else next.delete("view");
    setParams(next, { replace: true });
  };
  return (
    <section aria-label="할 일" className={panel}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <QuickAdd kind="task" spaceId={space.id} />
        </div>
        <fieldset
          aria-label="보기"
          className="m-0 flex h-[50px] items-center gap-0.5 border-0 p-0"
        >
          {(
            [
              [false, "목록", ListIcon],
              [true, "보드", BoardIcon],
            ] as const
          ).map(([isBoard, name, Icon]) => (
            <button
              key={name}
              type="button"
              aria-label={name}
              title={name}
              aria-pressed={board === isBoard}
              className={`${btn.icon} ${board === isBoard ? "bg-inset text-ink" : ""}`}
              onClick={() => show(isBoard)}
            >
              <Icon size={16} />
            </button>
          ))}
        </fieldset>
      </div>
      {isPending ? (
        <Skeleton />
      ) : board ? (
        <Board tasks={tasks} />
      ) : (
        <div ref={root} className="content-in relative flex flex-col gap-5">
          {open.length === 0 && (
            <Empty>
              {done.length ? "남은 할 일이 없어요." : "아직 할 일이 없어요."}
            </Empty>
          )}
          {DUE_GROUPS.map(([id, name]) => {
            const rows = open.filter((t) => dueGroup(t.due_at, now) === id);
            return (
              rows.length > 0 && (
                <section key={id} aria-label={name}>
                  {/* Nothing has a date: a heading would say nothing. */}
                  {!(id === "none" && rows.length === open.length) && (
                    <h2 className={groupTitle}>{name}</h2>
                  )}
                  <ul className={list}>
                    {rows.map((t) => (
                      <TaskItem key={t.id} task={t} onFinish={onFinish} />
                    ))}
                  </ul>
                </section>
              )
            );
          })}
          {done.length > 0 && (
            <details>
              <summary className="cursor-pointer text-[12px] text-meta transition-colors hover:text-ink">
                끝낸 일 {done.length}개
              </summary>
              <ul className={`${list} mt-1`}>
                {done.map((t) => (
                  <TaskItem key={t.id} task={t} onFinish={onFinish} />
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </section>
  );
}

function EventsTab({ space }: { space: Space }) {
  const { data: events = [], isPending } = useEvents(space.id);
  const remove = useDeleteEvent();
  const root = useFlip<HTMLDivElement>();
  const now = new Date();
  const dayOf = (e: CalendarEvent) =>
    e.starts_at ? new Date(e.starts_at) : new Date(`${e.start_date}T00:00:00`);
  const byStart = [...events].sort(
    (a, b) => dayOf(a).getTime() - dayOf(b).getTime(),
  );
  const repeating = byStart.filter((e) => e.rrule);
  const once = byStart.filter((e) => !e.rrule);
  const past = once.filter((e) => daysUntil(dayOf(e), now) < 0).reverse();
  const days = new Map<string, CalendarEvent[]>();
  for (const e of once.filter((e) => !past.includes(e))) {
    const day = formatDay(dayOf(e), now);
    days.set(day, [...(days.get(day) ?? []), e]);
  }
  const row = (e: CalendarEvent, when: string) => (
    <li
      key={e.id}
      data-flip={e.id}
      className="flex min-h-11 items-center gap-3 border-b border-line-soft text-[13.5px] last:border-b-0"
    >
      <span className="w-[104px] shrink-0 text-[12px] text-meta tabular-nums">
        {when}
      </span>
      <span className="min-w-0 flex-1 truncate">{e.title}</span>
      <DeleteButton
        outside
        label={`${e.title} 지우기`}
        onClick={() => remove.mutate(e.id)}
      />
    </li>
  );
  const hours = (e: CalendarEvent) =>
    e.starts_at
      ? formatClock(new Date(e.starts_at)) +
        (e.ends_at ? `–${formatClock(new Date(e.ends_at))}` : "")
      : "종일";
  const weekday = (e: CalendarEvent) =>
    `${dayOf(e).toLocaleDateString("ko-KR", { weekday: "short" })} ${hours(e)}`;
  return (
    <section aria-label="일정" className={panel}>
      <QuickAdd kind="event" spaceId={space.id} />
      {isPending ? (
        <Skeleton />
      ) : (
        <div ref={root} className="content-in relative flex flex-col gap-5">
          {days.size + repeating.length === 0 && (
            <Empty>
              {past.length ? "다가오는 일정이 없어요." : "아직 일정이 없어요."}
            </Empty>
          )}
          {[...days].map(([day, rows]) => (
            <section key={day} aria-label={day}>
              <h2 className={groupTitle}>{day}</h2>
              <ul className={list}>{rows.map((e) => row(e, hours(e)))}</ul>
            </section>
          ))}
          {repeating.length > 0 && (
            <section aria-label="반복 일정">
              <h2 className={groupTitle}>반복</h2>
              <ul className={list}>
                {repeating.map((e) => row(e, weekday(e)))}
              </ul>
            </section>
          )}
          {past.length > 0 && (
            <details>
              <summary className="cursor-pointer text-[12px] text-meta transition-colors hover:text-ink">
                지난 일정 {past.length}개
              </summary>
              <ul className={`${list} mt-1`}>
                {past.map((e) =>
                  row(
                    e,
                    dayOf(e).toLocaleDateString("ko-KR", {
                      year: "numeric",
                      month: "numeric",
                      day: "numeric",
                    }),
                  ),
                )}
              </ul>
            </details>
          )}
        </div>
      )}
    </section>
  );
}

function MemoriesTab({ space }: { space: Space }) {
  const { data: all = [], isPending } = useMemories(space.id);
  const { data: main = [] } = useMemories();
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
  // Used everywhere but not said here (in another space, or by an outside agent).
  const everywhere = main.filter(
    (m) => !m.superseded_by_id && m.source_space_id !== space.id,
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
      <ErrorText error={create.error} />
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
              <h2 className={groupTitle}>
                확인할 기억 {pending.length}개. 확인해야 쓰여요
              </h2>
              <ul className={list}>{pending.map(row)}</ul>
            </section>
          )}
          {inUse.length > 0 && <ul className={list}>{inUse.map(row)}</ul>}
          {off.length > 0 && (
            <details>
              <summary className="cursor-pointer text-[12px] text-text-3">
                사용 중지·만료 {off.length}
              </summary>
              <ul className={list}>{off.map(row)}</ul>
            </details>
          )}
        </>
      )}
      {everywhere.length > 0 && (
        <details>
          <summary className="cursor-pointer text-[12px] text-text-3">
            다른 곳에서 남긴, 어디서나 쓰는 기억 {everywhere.length}
          </summary>
          <ul className={list}>{everywhere.map(row)}</ul>
        </details>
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

  const { data: tasks = [] } = useTasks(spaceId);
  const left = tasks.filter((t) => t.status !== "done").length;

  if (!space)
    return (
      <div className={page}>
        {isPending ? <Skeleton /> : <Empty>이 영역을 찾을 수 없어요.</Empty>}
      </div>
    );

  return (
    <div
      className={`${draftId ? page.replace("max-w-[840px]", "max-w-[1440px]") : page} min-h-full gap-6 ${
        tab === "chat" ? "" : "pb-10 max-md:pb-6" // the chat's composer sits on the bottom edge
      }`}
    >
      <PageHeader
        title={
          <>
            <span className="text-hash">#</span> {space.name}
          </>
        }
      >
        {space.private && (
          <span className="pt-2">
            <Chip>비공개</Chip>
          </span>
        )}
        <button
          type="button"
          aria-label="스페이스 설정"
          title="이름 바꾸기 · 비공개 · 삭제"
          className={`${btn.icon} mt-0.5`}
          onClick={() => setSettings(true)}
        >
          <SettingsIcon />
        </button>
        <SpaceSettingsDialog
          space={space}
          open={settings}
          onClose={() => setSettings(false)}
        />
      </PageHeader>
      <Tabs
        label="스페이스 보기"
        value={tab}
        tabs={TABS.map(
          ([id, name]) =>
            [
              id,
              id === "tasks" && left > 0 ? (
                <>
                  {name}{" "}
                  <span className="font-normal text-meta">
                    <Count value={left} />
                  </span>
                </>
              ) : (
                name
              ),
            ] as const,
        )}
        onChange={(id) =>
          setParams(id === "chat" ? {} : { tab: id }, { replace: true })
        }
      />
      {tab === "chat" && (
        <DraftOpener.Provider value={openDraft}>
          {draftId ? (
            <>
              <div className="md:hidden">
                <Tabs
                  label="대화와 초안"
                  value={mobileView}
                  tabs={[
                    ["chat", "대화"],
                    ["draft", "초안"],
                  ]}
                  onChange={setMobileView}
                />
              </div>
              <div
                data-testid="draft-split"
                className="grid grow gap-8 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]"
              >
                <div
                  className={`flex min-w-0 flex-col ${mobileView === "draft" ? "max-md:hidden" : ""}`}
                >
                  <SpaceChat space={space} beside={mobileView} />
                </div>
                <aside
                  aria-label="초안 패널"
                  className={`panel-in min-w-0 self-start rounded-3xl border border-line-soft bg-card p-5 md:sticky md:top-4 md:max-h-[calc(100dvh-2rem)] md:overflow-y-auto max-md:p-4 ${mobileView === "chat" ? "max-md:hidden" : ""}`}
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
