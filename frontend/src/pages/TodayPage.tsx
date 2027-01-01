import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  type CalendarEvent,
  type Dream,
  type DreamRun,
  type Task,
  useAcceptDream,
  useDismissDream,
  useDreamNow,
  useFinishTask,
  useSpaces,
  useToday,
} from "../api";
import { pastLaptop } from "../browserPanel";
import { ApprovalCard, SpaceChat } from "../chat";
import { FollowUpCard } from "../followUps";
import { locale, t } from "../i18n";
import { MemoryRow } from "../memories";
import { calm, usePassed } from "../motion";
import { DayRibbon } from "../ribbon";
import type { Ask } from "../tray";
import {
  btn,
  Count,
  column,
  DueLabel,
  ErrorText,
  Floating,
  PageHeader,
  page,
  Skeleton,
  TaskCheck,
  usePageName,
} from "../ui";
import { countWord, formatSpan } from "../when";

const dayFormat = new Intl.DateTimeFormat(locale(), {
  month: "long",
  day: "numeric",
  weekday: "long",
});

const SKIPPED: Record<string, string> = {
  no_local_provider: t(
    "이 Mac이나 내 네트워크의 모델이 없어 제안을 만들지 않았어요. 설정에서 로컬 모델을 연결해 주세요.",
    "There's no model on this Mac or your network, so no suggestions were made. Connect a local model in Settings.",
  ),
  model_error: t(
    "모델 답을 읽지 못했어요. 잠시 뒤 다시 해 주세요.",
    "Couldn't read the model's answer. Try again in a moment.",
  ),
  none_new: t("새로 제안할 일이 없어요.", "Nothing new to suggest."),
};

/** The current minute, so countdowns and the ribbon keep up. */
function useMinute(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = setTimeout(
      () => setNow(new Date()),
      60_000 - (now.getTime() % 60_000),
    );
    return () => clearTimeout(timer);
  }, [now]);
  return now;
}

/** The day in at most two sentences: what is next, then what is due. */
export function headline(
  events: CalendarEvent[],
  tasks: Task[],
  now: Date,
): string {
  const at = (iso: string | null) => (iso ? new Date(iso).getTime() : 0);
  const next = events.find((e) => at(e.starts_at) > now.getTime());
  const current = events.find(
    (e) => at(e.starts_at) <= now.getTime() && at(e.ends_at) > now.getTime(),
  );
  const late = tasks.filter((t) => at(t.due_at) < now.getTime()).length;
  const left = tasks.length - late;
  const first = current
    ? t(
        `${current.title}, ${formatSpan(at(current.ends_at) - now.getTime())} 뒤에 끝나요.`,
        `${current.title} ends in ${formatSpan(at(current.ends_at) - now.getTime())}.`,
      )
    : next
      ? t(
          `${next.title}까지 ${formatSpan(at(next.starts_at) - now.getTime())}.`,
          `${next.title} starts in ${formatSpan(at(next.starts_at) - now.getTime())}.`,
        )
      : "";
  const second = left
    ? t(
        `오늘 마감은 ${countWord(left)} 남았어요.`,
        `You have ${countWord(left)} ${left === 1 ? "task" : "tasks"} due today.`,
      )
    : late
      ? t(
          `지난 마감이 ${countWord(late)} 있어요.`,
          `You have ${countWord(late)} overdue ${late === 1 ? "task" : "tasks"}.`,
        )
      : "";
  return (
    [first, second].filter(Boolean).join(" ") ||
    (events.length
      ? t("오늘 일정은 다 끝났어요.", "No more events today.")
      : t("오늘은 일정도 마감도 없어요.", "Nothing scheduled or due today."))
  );
}

/** Stays at the top once the headline has scrolled away; a click goes back up. */
function SlimBar({ children }: { children: ReactNode }) {
  const mark = useRef<HTMLDivElement>(null);
  const [passed, away] = usePassed();
  return (
    <div ref={mark} className="contents">
      <div ref={passed} className="absolute top-24 h-px" />
      <Floating>
        <div className={`${column} absolute inset-x-0 top-0 z-10`}>
          <button
            type="button"
            hidden={!away}
            title={t("맨 위로", "Back to top")}
            className="toast-motion glass slim pointer-events-auto -mx-2 flex h-11 cursor-pointer items-center border-b border-line-soft bg-page px-2 text-left text-[13.5px] text-text-2 hover:text-ink"
            onClick={(event) => {
              event.currentTarget.blur(); // hiding a focused button stops the scroll
              mark.current
                ?.closest("[data-scroller]")
                ?.scrollTo({ top: 0, behavior: calm() ? "auto" : "smooth" });
            }}
          >
            <span className="truncate">{children}</span>
          </button>
        </div>
      </Floating>
    </div>
  );
}

function TaskRow({ task, now }: { task: Task; now: Date }) {
  const finish = useFinishTask();
  const done = task.status === "done";
  return (
    <li className="flex min-h-10 items-center gap-3 border-b border-line-soft text-[13.5px] last:border-b-0">
      <TaskCheck
        title={task.title}
        status={task.status}
        disabled={done}
        onChange={() => finish(task)}
      />
      <span
        className={`min-w-0 flex-1 truncate transition-colors duration-200 ${done ? "text-meta" : "text-text"}`}
      >
        {task.title}
      </span>
      <DueLabel at={task.due_at} done={done} now={now} />
    </li>
  );
}

function DreamCard({
  dream,
  accept,
}: {
  dream: Dream;
  accept: ReturnType<typeof useAcceptDream>;
}) {
  const dismiss = useDismissDream();
  return (
    <div className="flex flex-col gap-1.5">
      <span className="flex min-h-5 items-center pr-36 text-[12px] font-medium text-text-2">
        {t("Argos의 제안", "Suggestion from Argos")}
      </span>
      <p className="m-0 text-[15px] font-medium break-keep text-ink">
        {dream.title}
      </p>
      {dream.body && (
        <p className="m-0 text-[13.5px] break-keep text-text-2">{dream.body}</p>
      )}
      <ErrorText
        error={
          dismiss.error ?? (accept.variables === dream.id ? accept.error : null)
        }
      />
      <div className="mt-1.5 flex gap-1">
        {/* The server starts the #today turn; a refused one leaves this pending. */}
        <button
          type="button"
          className={`${btn.cta} tray-choice`}
          disabled={accept.isPending}
          onClick={() => accept.mutate(dream.id)}
        >
          {t("수락", "Accept")}
        </button>
        <button
          type="button"
          className={btn.ghost}
          disabled={dismiss.isPending}
          onClick={() => dismiss.mutate(dream.id)}
        >
          {t("넘기기", "Skip")}
        </button>
      </div>
    </div>
  );
}

const list = "m-0 flex list-none flex-col p-0";

/** Today: the day in a sentence and on a ribbon, what is due, then the #today
 * conversation. What waits for a decision sits on the composer, one at a time. */
export function TodayPage() {
  usePageName(t("오늘", "Today"));
  const { data: today, error, isPending } = useToday();
  const { data: spaces = [] } = useSpaces();
  const todaySpace = spaces.find((s) => s.id === today?.today_space_id);
  const accept = useAcceptDream();
  const dream = useDreamNow();
  const lastRun = dream.data as DreamRun | undefined;
  const now = useMinute();

  const events = today?.events ?? [];
  // A task ticked here stays in its place, done, until the page is left.
  const [listed, setListed] = useState<string[]>([]);
  const due = today?.due_tasks ?? [];
  const doneHere = (today?.done_tasks ?? []).filter((t) =>
    listed.includes(t.id),
  );
  const tasks = [...due, ...doneHere].sort((a, b) =>
    (a.due_at ?? "").localeCompare(b.due_at ?? ""),
  );
  const missing = due.some((t) => !listed.includes(t.id));
  useEffect(() => {
    if (missing) setListed((ids) => [...ids, ...due.map((t) => t.id)]);
  }, [missing, due]);

  const open = due.filter((t) => t.status !== "done");
  const allDay = events.filter((e) => !e.starts_at);
  const sentence = headline(events, open, now);
  const done = today?.done_tasks ?? [];
  const memories = today?.memories ?? [];
  const pending = today?.pending_memories ?? [];
  const more = [
    done.length &&
      t(
        `끝낸 일 ${done.length}`,
        `${done.length} completed ${done.length === 1 ? "task" : "tasks"}`,
      ),
    memories.length &&
      t(
        `기억 ${memories.length}`,
        `${memories.length} ${memories.length === 1 ? "memory" : "memories"}`,
      ),
    pending.length &&
      t(
        `확인할 기억 ${pending.length}`,
        `${pending.length} ${pending.length === 1 ? "memory" : "memories"} to confirm`,
      ),
  ].filter(Boolean);

  const date = today && dayFormat.format(new Date(`${today.day}T12:00:00`));

  const asks: Ask[] = [
    ...(today?.approvals ?? []).map((a) => ({
      id: a.id,
      runId: a.run_id,
      card: <ApprovalCard approval={a} />,
    })),
    ...(today?.follow_ups ?? []).map((f) => ({
      id: f.id,
      card: <FollowUpCard followUp={f} />,
    })),
    ...(today?.suggestions ?? []).map((s) => ({
      id: s.id,
      card: <DreamCard dream={s} accept={accept} />,
    })),
  ];

  return (
    <div className={`${page} relative min-h-full gap-6`}>
      <SlimBar>{sentence}</SlimBar>
      <PageHeader
        title={
          today ? (
            <span key={sentence} className="content-in">
              {sentence}
            </span>
          ) : (
            t("오늘", "Today")
          )
        }
      >
        <span className="shrink-0 pt-2.5 text-[13.5px] whitespace-nowrap text-meta max-md:hidden">
          {date}
        </span>
      </PageHeader>
      <p className="m-0 -mt-4 text-[13.5px] text-meta md:hidden">{date}</p>
      <ErrorText error={error} />
      {isPending ? (
        <Skeleton />
      ) : (
        <div className={`flex flex-col gap-6 ${pastLaptop}`}>
          {allDay.length > 0 && (
            <p className="m-0 -mt-3 text-[13.5px] text-text-2">
              {t("종일", "All day:")} {allDay.map((e) => e.title).join(", ")}
            </p>
          )}
          <DayRibbon
            events={events}
            tasks={tasks.filter(
              (t) =>
                t.due_at &&
                new Date(t.due_at).toDateString() === now.toDateString(),
            )}
            now={now}
          />
          {tasks.length > 0 && (
            <section aria-label={t("마감", "Due")}>
              <ul className={list}>
                {tasks.map((t) => (
                  <TaskRow key={t.id} task={t} now={now} />
                ))}
              </ul>
            </section>
          )}
          <details className="group/more text-[13.5px]">
            <summary className="cursor-pointer text-[12px] text-meta transition-colors hover:text-ink">
              {more.length
                ? more.join(", ")
                : t("끝낸 일과 기억", "Completed tasks and memories")}
            </summary>
            <div className="flex flex-col gap-5 pt-4">
              {done.length > 0 && (
                <section aria-label={t("끝낸 일", "Completed tasks")}>
                  <h2 className="m-0 mb-1 text-[12px] font-medium text-text-3">
                    {t("끝낸 일", "Completed tasks")}
                  </h2>
                  <ul className={`${list} gap-1`}>
                    {done.map((t) => (
                      <li key={t.id} className="truncate text-text-2">
                        {t.title}
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {pending.length > 0 && (
                <section aria-label={t("확인 대기", "Memories to confirm")}>
                  <h2 className="m-0 mb-1 text-[12px] font-medium text-text-3">
                    {t("확인할 기억", "Memories to confirm")}{" "}
                    <Count value={pending.length} />
                  </h2>
                  <ul className={list}>
                    {pending.map((m) => (
                      <MemoryRow key={m.id} memory={m} />
                    ))}
                  </ul>
                </section>
              )}
              {memories.length > 0 && (
                <section aria-label={t("기억", "Memories")}>
                  <h2 className="m-0 mb-1 text-[12px] font-medium text-text-3">
                    {t("기억", "Memories")}
                  </h2>
                  <ul className={list}>
                    {memories.map((m) => (
                      <MemoryRow key={m.id} memory={m} />
                    ))}
                  </ul>
                </section>
              )}
              {more.length === 0 && (
                <p className="m-0 text-meta">
                  {t(
                    "지난 하루 동안 끝낸 일도, 남긴 기억도 없어요.",
                    "No completed tasks or new memories in the past day.",
                  )}
                </p>
              )}
              <div className="flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  className={btn.outline}
                  title={t(
                    "지금 데이터를 보고 같이 정할 일을 제안해요",
                    "Looks at your data now and suggests things to decide together",
                  )}
                  disabled={dream.isPending}
                  onClick={() => dream.mutate()}
                >
                  {dream.isPending ? (
                    <span className="working-text">
                      {t("제안 만드는 중…", "Making suggestions…")}
                    </span>
                  ) : (
                    t("지금 제안 만들기", "Suggest now")
                  )}
                </button>
                <span className="text-[12px] text-meta" aria-live="polite">
                  {lastRun?.skipped &&
                    (SKIPPED[lastRun.skipped] ?? lastRun.skipped)}
                </span>
                <ErrorText error={dream.error} />
              </div>
            </div>
          </details>
        </div>
      )}

      {todaySpace && today && (
        <SpaceChat
          space={todaySpace}
          asks={asks}
          fromTop
          placeholder={t(
            "Argos에게 말 걸기. 메모만 남겨도 정리해요",
            "Message Argos, or just jot down a note",
          )}
          empty={t(
            "일정 확인, 할 일 정리, 떠오른 메모까지 여기서 시작해요.",
            "Check your schedule, sort out your tasks or jot down a thought. Start here.",
          )}
        />
      )}
    </div>
  );
}
