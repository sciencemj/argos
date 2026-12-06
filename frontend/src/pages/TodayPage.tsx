import type { ReactNode } from "react";
import {
  type CalendarEvent,
  type Dream,
  type DreamRun,
  type Task,
  useAcceptDream,
  useDismissDream,
  useDreamNow,
  useSpaces,
  useToday,
  useUpdateTask,
} from "../api";
import { ApprovalCard, SpaceChat } from "../chat";
import { btn, Chip, card, Empty, ErrorText } from "../ui";

const dayFormat = new Intl.DateTimeFormat("ko-KR", {
  month: "long",
  day: "numeric",
  weekday: "long",
});
const clock = new Intl.DateTimeFormat("ko-KR", {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const due = new Intl.DateTimeFormat("ko-KR", {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const SKIPPED: Record<string, string> = {
  no_local_provider:
    "이 Mac이나 내 네트워크의 모델이 없어 제안을 만들지 않았어요. 설정에서 로컬 모델을 연결해 주세요.",
  model_error: "모델 답을 읽지 못했어요. 잠시 뒤 다시 해 주세요.",
  none_new: "새로 제안할 일이 없어요.",
};

function Section({
  title,
  action,
  children,
}: {
  title: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      aria-label={title}
      className={`${card} flex flex-col gap-3 rounded-[28px] px-6 pt-5 pb-5 max-md:rounded-3xl max-md:px-[18px]`}
    >
      <div className="flex min-h-9 items-center justify-between gap-2">
        <h2 className="m-0 text-[15px] font-medium text-ink">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function EventRow({ event }: { event: CalendarEvent }) {
  return (
    <li className="flex min-h-9 items-center gap-3 text-[13.5px]">
      <span className="w-[92px] shrink-0 font-mono text-[12px] text-meta">
        {event.starts_at
          ? `${clock.format(new Date(event.starts_at))}${
              event.ends_at ? `–${clock.format(new Date(event.ends_at))}` : ""
            }`
          : "종일"}
      </span>
      <span className="min-w-0 flex-1 truncate text-text">{event.title}</span>
      {event.rrule && <Chip>반복</Chip>}
    </li>
  );
}

function TaskRow({ task, overdue }: { task: Task; overdue: boolean }) {
  const update = useUpdateTask();
  return (
    <li className="flex min-h-9 items-center gap-3 text-[13.5px]">
      <input
        type="checkbox"
        aria-label={`${task.title} 끝냄`}
        className="size-4 shrink-0 accent-[var(--cta)]"
        checked={task.status === "done"}
        disabled={update.isPending}
        onChange={() => update.mutate({ id: task.id, status: "done" })}
      />
      <span className="min-w-0 flex-1 truncate text-text">{task.title}</span>
      {overdue && (
        <span className="shrink-0 rounded-full bg-danger-bg px-[9px] py-0.5 text-[11.5px] font-medium text-danger">
          지남
        </span>
      )}
      {task.due_at && (
        <span className="shrink-0 font-mono text-[11.5px] text-meta">
          {due.format(new Date(task.due_at))}
        </span>
      )}
    </li>
  );
}

function DreamCard({
  dream,
  onAccept,
  accepting,
}: {
  dream: Dream;
  onAccept: (dream: Dream) => void;
  accepting: boolean;
}) {
  const dismiss = useDismissDream();
  return (
    <div className="flex flex-col gap-2 rounded-2xl bg-inset p-3">
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <Chip>제안</Chip>
        <span className="font-medium text-ink">{dream.title}</span>
      </div>
      {dream.body && (
        <p className="m-0 text-[12.5px] text-text-2">{dream.body}</p>
      )}
      <ErrorText error={dismiss.error} />
      <div className="flex justify-end gap-2">
        <button
          type="button"
          className={btn.ghost}
          disabled={dismiss.isPending}
          onClick={() => dismiss.mutate(dream.id)}
        >
          넘기기
        </button>
        <button
          type="button"
          className={btn.outline}
          disabled={accepting}
          onClick={() => onAccept(dream)}
        >
          수락
        </button>
      </div>
    </div>
  );
}

/** Today companion: a briefing read from the database, what waits for the user, and
 * the #today main chat. */
export function TodayPage() {
  const { data: today, error, isPending } = useToday();
  const { data: spaces = [] } = useSpaces();
  const todaySpace = spaces.find((s) => s.id === today?.today_space_id);
  const accept = useAcceptDream();
  const dream = useDreamNow();
  const now = Date.now();

  // The server starts the #today turn; a refused turn leaves the suggestion pending.
  const onAccept = (suggestion: Dream) => accept.mutate(suggestion.id);

  const events = today?.events ?? [];
  const tasks = today?.due_tasks ?? [];
  const overdue = (t: Task) => !!t.due_at && new Date(t.due_at).getTime() < now;
  const lateCount = tasks.filter(overdue).length;
  const decide =
    (today?.approvals.length ?? 0) + (today?.suggestions.length ?? 0);
  const summary = today
    ? [
        `일정 ${events.length}개`,
        `마감 ${tasks.length}개${lateCount ? ` (지난 ${lateCount}개)` : ""}`,
        `같이 정할 일 ${decide}개`,
      ].join(" · ")
    : "";
  const lastRun = dream.data as DreamRun | undefined;

  return (
    <div className="mx-auto flex w-full max-w-[920px] flex-col gap-6 px-10 py-10 max-md:px-4 max-md:py-6">
      <header className="flex flex-col gap-1.5">
        <span className="text-[13px] text-meta">
          {today ? dayFormat.format(new Date(`${today.day}T12:00:00`)) : " "}
        </span>
        <h1 className="m-0 text-[clamp(27px,3.3vw,38px)] leading-[1.28] font-light tracking-[-0.03em] text-balance text-ink">
          오늘
        </h1>
        <p className="m-0 text-[14px] text-text-2">
          {isPending ? "브리핑을 준비하는 중…" : summary}
        </p>
        <ErrorText error={error} />
      </header>

      <div className="grid grid-cols-2 gap-6 max-md:grid-cols-1">
        <Section title="오늘 일정">
          {events.length === 0 ? (
            <Empty>오늘은 일정이 없어요.</Empty>
          ) : (
            <ol className="m-0 flex list-none flex-col p-0">
              {events.map((e) => (
                <EventRow
                  key={`${e.id}-${e.starts_at ?? e.start_date}`}
                  event={e}
                />
              ))}
            </ol>
          )}
        </Section>
        <Section title="마감">
          {tasks.length === 0 ? (
            <Empty>오늘까지 마감인 할 일이 없어요.</Empty>
          ) : (
            <ul className="m-0 flex list-none flex-col p-0">
              {tasks.map((t) => (
                <TaskRow key={t.id} task={t} overdue={overdue(t)} />
              ))}
            </ul>
          )}
        </Section>
      </div>

      <Section
        title="같이 정할 일"
        action={
          <button
            type="button"
            className={btn.ghost}
            disabled={dream.isPending}
            onClick={() => dream.mutate()}
          >
            {dream.isPending ? "제안 만드는 중…" : "지금 제안 생성"}
          </button>
        }
      >
        <ErrorText error={dream.error ?? accept.error} />
        {lastRun?.skipped && (
          <p className="m-0 text-[12.5px] text-meta" aria-live="polite">
            {SKIPPED[lastRun.skipped] ?? lastRun.skipped}
          </p>
        )}
        {decide === 0 ? (
          <Empty>지금은 정할 일이 없어요.</Empty>
        ) : (
          <div className="flex flex-col gap-2">
            {today?.approvals.map((a) => (
              <ApprovalCard key={a.id} approval={a} />
            ))}
            {today?.suggestions.map((s) => (
              <DreamCard
                key={s.id}
                dream={s}
                onAccept={onAccept}
                accepting={accept.isPending}
              />
            ))}
          </div>
        )}
      </Section>

      {todaySpace && (
        <section aria-label="메인 채팅" className="flex flex-col gap-3">
          <h2 className="m-0 text-[15px] font-medium text-ink">
            <span className="text-hash">#</span> today
          </h2>
          <SpaceChat space={todaySpace} />
        </section>
      )}

      <div className="grid grid-cols-2 gap-6 max-md:grid-cols-1">
        <Section title="먼저 해 둔 일">
          {today?.done_tasks.length ? (
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {today.done_tasks.map((t) => (
                <li key={t.id} className="truncate text-[13.5px] text-text-2">
                  {t.title}
                </li>
              ))}
            </ul>
          ) : (
            <Empty>지난 하루 동안 끝낸 일이 없어요.</Empty>
          )}
        </Section>
        <Section title="기억">
          {today?.memories.length ? (
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {today.memories.map((m) => (
                <li key={m.id} className="text-[13.5px] text-text-2">
                  {m.content}
                </li>
              ))}
            </ul>
          ) : (
            <Empty>아직 기억이 없어요.</Empty>
          )}
        </Section>
      </div>
    </div>
  );
}
