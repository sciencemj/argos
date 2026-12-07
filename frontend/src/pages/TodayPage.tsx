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
import { ChevronDownIcon } from "../icons";
import { btn, Chip, card, ErrorText } from "../ui";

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

/** One list in the briefing strip. */
function Block({
  title,
  empty,
  children,
}: {
  title: string;
  empty: string | false;
  children: ReactNode;
}) {
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-1">
      <h3 className="m-0 text-[12.5px] font-medium text-text-3">{title}</h3>
      {empty ? (
        <p className="m-0 py-1.5 text-[13px] text-meta">{empty}</p>
      ) : (
        children
      )}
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

/** Today companion, chat first: a one-line briefing strip that opens to the day's
 * lists, what waits for a decision, then the #today conversation with its composer
 * pinned to the bottom. */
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
  const next = events.find(
    (e) => e.starts_at && new Date(e.starts_at).getTime() > now,
  );
  const lastRun = dream.data as DreamRun | undefined;

  return (
    <div className="mx-auto flex min-h-full w-full max-w-[920px] flex-col gap-4 px-10 pt-8 max-md:gap-3 max-md:px-4 max-md:pt-5">
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-1">
        <div className="flex flex-col gap-0.5">
          <span className="text-[13px] text-meta">
            {today ? dayFormat.format(new Date(`${today.day}T12:00:00`)) : " "}
          </span>
          <h1 className="m-0 text-[clamp(24px,2.6vw,30px)] leading-[1.25] font-light tracking-[-0.03em] text-ink">
            오늘
          </h1>
        </div>
        <p className="m-0 text-[13px] text-text-2">
          {isPending ? "브리핑을 준비하는 중…" : summary}
        </p>
      </header>
      <ErrorText error={error} />

      <details className={`${card} group rounded-2xl`}>
        <summary className="flex min-h-12 cursor-pointer list-none items-center gap-3 rounded-2xl px-4 py-2.5 [&::-webkit-details-marker]:hidden">
          <span className="shrink-0 text-[13.5px] font-medium text-ink">
            오늘 브리핑
          </span>
          <span className="min-w-0 flex-1 truncate text-[13px] text-text-2">
            {next?.starts_at
              ? `다음 일정 ${clock.format(new Date(next.starts_at))} ${next.title}`
              : events.length
                ? "남은 시간 약속이 없어요"
                : "오늘은 일정이 없어요"}
            {lateCount ? ` · 지난 마감 ${lateCount}개` : ""}
          </span>
          <span className="shrink-0 text-text-3 transition-transform duration-150 group-open:rotate-180">
            <ChevronDownIcon />
          </span>
        </summary>
        <div className="grid grid-cols-2 gap-x-8 gap-y-5 border-t border-line-soft px-4 pt-3.5 pb-4 max-md:grid-cols-1">
          <Block
            title="오늘 일정"
            empty={!events.length && "오늘은 일정이 없어요."}
          >
            <ol className="m-0 flex list-none flex-col p-0">
              {events.map((e) => (
                <EventRow
                  key={`${e.id}-${e.starts_at ?? e.start_date}`}
                  event={e}
                />
              ))}
            </ol>
          </Block>
          <Block
            title="마감"
            empty={!tasks.length && "오늘까지 마감인 할 일이 없어요."}
          >
            <ul className="m-0 flex list-none flex-col p-0">
              {tasks.map((t) => (
                <TaskRow key={t.id} task={t} overdue={overdue(t)} />
              ))}
            </ul>
          </Block>
          <Block
            title="먼저 해 둔 일"
            empty={
              !today?.done_tasks.length && "지난 하루 동안 끝낸 일이 없어요."
            }
          >
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {today?.done_tasks.map((t) => (
                <li key={t.id} className="truncate text-[13.5px] text-text-2">
                  {t.title}
                </li>
              ))}
            </ul>
          </Block>
          <Block
            title="기억"
            empty={!today?.memories.length && "아직 기억이 없어요."}
          >
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {today?.memories.map((m) => (
                <li key={m.id} className="text-[13.5px] text-text-2">
                  {m.content}
                </li>
              ))}
            </ul>
          </Block>
        </div>
      </details>

      <section
        aria-label="같이 정할 일"
        className={`${card} flex flex-col gap-2 rounded-2xl px-4 py-2`}
      >
        <div className="flex min-h-9 flex-wrap items-center gap-x-3 gap-y-1">
          <h2 className="m-0 text-[13.5px] font-medium text-ink">
            같이 정할 일
          </h2>
          {decide === 0 && (
            <span className="text-[13px] text-meta">
              지금은 정할 일이 없어요.
            </span>
          )}
          <button
            type="button"
            className={`${btn.ghost} ml-auto h-8`}
            disabled={dream.isPending}
            onClick={() => dream.mutate()}
          >
            {dream.isPending ? "제안 만드는 중…" : "지금 제안 생성"}
          </button>
        </div>
        <ErrorText error={dream.error ?? accept.error} />
        {lastRun?.skipped && (
          <p className="m-0 text-[12.5px] text-meta" aria-live="polite">
            {SKIPPED[lastRun.skipped] ?? lastRun.skipped}
          </p>
        )}
        {decide > 0 && (
          <div className="flex flex-col gap-2 pb-2">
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
      </section>

      {todaySpace && (
        <section
          aria-label="메인 채팅"
          className="flex grow flex-col gap-3 border-t border-line-soft pt-5"
        >
          <h2 className="m-0 text-[15px] font-medium text-ink">
            <span className="text-hash">#</span> today
          </h2>
          <SpaceChat
            space={todaySpace}
            placeholder="Argos에게 말 걸기. 오늘 할 일을 묻거나 메모만 남겨도 정리해요"
            empty="오늘 무엇이든 물어보세요. 일정 확인, 할 일 정리, 떠오른 메모까지 여기서 시작해요."
          />
        </section>
      )}
    </div>
  );
}
