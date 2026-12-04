import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type Suggestion,
  type Task,
  useActOnSuggestion,
  useChannels,
  useOpenInbox,
  useRoutines,
  useTasks,
  useThread,
  useToday,
  useTodayCompanion,
} from "../api";
import { dday, fmt } from "../dates";
import { Composer } from "../feed";
import { language, t, tr, tt } from "../i18n";
import { DogIcon } from "../icons";
import { MascotSlot } from "../mascot/MascotSlot";
import { countOverdue, deriveMood } from "../mascot/mood";
import {
  AskSection,
  DayRibbon,
  DidSection,
  KnowsSection,
  keepTodaySession,
  loc,
  nextEventText,
  QuickChips,
  Tiles,
  TodayConversation,
  useTodaySession,
} from "../todayCompanion";
import { btn, card, ErrorText } from "../ui";

function useNow(intervalMs = 30_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

/** "금요일 아침 브리핑" from the hour the briefing was made. */
function briefingName(at: Date): string {
  const hour = Number(fmt(at, "H"));
  const part =
    hour < 12
      ? t("아침", "morning")
      : hour < 18
        ? t("오후", "afternoon")
        : t("저녁", "evening");
  return t(
    `${fmt(at, "EEEE")} ${part} 브리핑`,
    `${fmt(at, "EEEE")} ${part} briefing`,
  );
}

/** Home (v0.3, 시안 A): Argos speaks first. One 920px column: the briefing with the
 * day ribbon and four summary tiles, what Argos already did, what to decide together,
 * why Argos sees it that way. Under it the main chat (#today): the open conversation
 * inline, and one composer that starts or continues it. */
export function TodayPage() {
  const now = useNow();
  const companion = useTodayCompanion();
  const today = useToday();
  const tasks = useTasks();
  const inbox = useOpenInbox();
  const routines = useRoutines();
  const channels = useChannels();
  const all = channels.data?.channels ?? [];
  const byId = new Map(all.map((c) => [c.id, c]));
  const system = (name: string) =>
    all.find((c) => c.kind === "system" && c.name === name);

  const data = companion.data;
  const { upcoming, overdue } = splitDue(today.data?.due_tasks ?? [], now);
  const mood = deriveMood({
    overdue: countOverdue(tasks.data ?? [], now),
    dueToday: today.data?.due_tasks.length ?? 0,
    inbox: today.data?.inbox_count ?? 0,
    doneThisWeek: today.data?.done_this_week ?? 0,
  });
  const at = data ? new Date(data.generated_at) : now;
  const chat = system("today");
  const [session, setSession, dropSession] = useTodaySession();
  const thread = useThread(session);
  const conversation =
    chat && thread.data?.root.channel_id === chat.id ? thread.data : undefined;
  // Only a definite miss drops the conversation; a network blip or 5xx keeps it.
  const missing =
    thread.error instanceof ApiError && thread.error.status === 404;
  const lost =
    session !== null && (missing || (!!thread.data && !!chat && !conversation));
  // Until the thread resolves, a send could start a new root instead of replying.
  const resolving = session !== null && !conversation && !lost;
  // A kept conversation that is gone (deleted, not #today): back to a fresh chat.
  useEffect(() => {
    if (lost && session) dropSession(session);
  });
  const openId = conversation?.root.id;
  // A `?session=` link that loads as #today is remembered for the next visit too.
  useEffect(() => {
    if (openId) keepTodaySession(openId);
  }, [openId]);
  const scroller = useRef<HTMLDivElement>(null);
  // A dream idea's prompt waits in the composer; the idea counts as accepted only once
  // the user sends it, so a closed page or failed send leaves the card where it was.
  const [draft, setDraft] = useState<{ text: string; key: number }>();
  const [dreamed, setDreamed] = useState<Suggestion | null>(null);
  const acceptDream = useActOnSuggestion();

  return (
    <div className="flex min-h-0 grow flex-col">
      <div ref={scroller} className="min-h-0 grow overflow-y-auto">
        <div className="mx-auto flex w-full max-w-[920px] flex-col px-10 pt-8 pb-6 max-md:px-4 max-md:pt-4">
          <section
            aria-label={tr("브리핑", "Briefing")}
            className={`${card} rounded-[28px] px-8 pt-[26px] pb-[22px] max-md:rounded-3xl max-md:px-[18px] max-md:pt-5 max-md:pb-[18px]`}
          >
            <div
              data-tauri-drag-region="deep"
              className="flex items-center gap-3 text-[13px] text-text-3"
            >
              <MascotSlot
                mood={mood}
                doneCount={today.data?.done_this_week ?? 0}
                className="size-[64px] max-md:size-[52px]"
                fallback={
                  <span className="text-ink">
                    <DogIcon size={44} />
                  </span>
                }
              />
              <div>
                <strong className="text-[15px] font-medium text-ink">
                  Argos
                </strong>
                <br />
                {briefingName(at)}
              </div>
              <span className="ml-auto text-[12px] text-meta max-md:hidden">
                {t(
                  `${fmt(at, "M월 d일 HH:mm")}에 정리`,
                  `Prepared ${fmt(at, "MMM d, HH:mm")}`,
                )}
              </span>
            </div>
            {data ? (
              <>
                <h1 className="m-0 mt-5 text-[clamp(27px,3.3vw,38px)] leading-[1.28] font-light tracking-[-0.03em] text-balance text-ink">
                  {loc(data.briefing.headline)}
                </h1>
                <p className="m-0 mt-3.5 max-w-[64ch] text-[16px] leading-[1.8] text-text-2 max-md:text-[15.5px]">
                  {loc(data.briefing.body)}
                </p>
              </>
            ) : (
              <h1 className="m-0 mt-5 text-[clamp(27px,3.3vw,38px)] leading-[1.28] font-light tracking-[-0.03em] text-ink">
                {companion.isError
                  ? tr(
                      "브리핑을 불러오지 못했어요.",
                      "Couldn't load the briefing.",
                    )
                  : tr("오늘을 정리하고 있어요…", "Putting today together…")}
              </h1>
            )}
            <ErrorText error={companion.error} />

            <section
              aria-label={tr("오늘 한눈에", "Today at a glance")}
              className="mt-6 border-t border-line-soft pt-5"
            >
              <div className="flex items-baseline gap-2.5 text-[12.5px] text-text-3">
                <strong className="text-[13.5px] font-medium text-ink">
                  {tr("오늘 한눈에", "Today at a glance")}
                </strong>
                {data && (
                  <span className="truncate">{nextEventText(data.ribbon)}</span>
                )}
                <span
                  aria-hidden="true"
                  className="ml-auto flex shrink-0 gap-3.5 text-[12px] text-meta max-md:hidden"
                >
                  <Legend swatch="bg-step-4">{tr("일정", "Events")}</Legend>
                  <Legend swatch="border-[1.5px] border-dashed border-step-3">
                    {tr(
                      "Argos가 쓰자고 한 빈 시간",
                      "Free time Argos suggests",
                    )}
                  </Legend>
                </span>
              </div>
              {data && <DayRibbon ribbon={data.ribbon} />}
              <Tiles
                upcoming={upcoming}
                overdue={overdue}
                routines={routines.data}
                inbox={inbox.data?.items ?? []}
                inboxChannel={system("inbox")}
                byId={byId}
                now={now}
              />
            </section>
          </section>

          {data && (
            <>
              <DidSection actions={data.autonomous_actions} />
              <AskSection
                suggestions={data.suggestions}
                byId={byId}
                now={now}
                onDraft={(s) => {
                  setDraft({ text: s.prompt ?? "", key: Date.now() });
                  setDreamed(s);
                }}
              />
              <KnowsSection memories={data.memories} />
            </>
          )}

          {chat && conversation && (
            <TodayConversation
              channel={chat}
              root={conversation.root}
              replies={conversation.replies}
              scroller={scroller}
              onNew={() => setSession(null)}
            />
          )}
        </div>
      </div>
      {chat && (
        <div className="mx-auto w-full max-w-[920px]">
          {resolving && thread.isError && (
            <div className="flex flex-wrap items-center gap-2 px-8 pt-2 max-md:px-4">
              <ErrorText error={thread.error} />
              <button
                type="button"
                className={btn.outline}
                onClick={() => thread.refetch()}
              >
                {tr("다시 시도", "Retry")}
              </button>
              <button
                type="button"
                className={btn.outline}
                onClick={() => setSession(null)}
              >
                {tr("새 대화", "New conversation")}
              </button>
            </div>
          )}
          <QuickChips
            channel={chat}
            root={conversation?.root}
            disabled={resolving}
            onStarted={(message) => setSession(message.id)}
          />
          <ErrorText error={acceptDream.error} />
          <Composer
            channel={chat}
            root={conversation?.root}
            disabled={resolving}
            agentSession
            chatBar
            draft={draft}
            onPosted={(message) => {
              if (!conversation) setSession(message.id);
              if (!dreamed) return;
              setDreamed(null); // the draft left the composer either way
              // Accepted only when what was sent still carries the drafted prompt; a
              // cleared or replaced draft leaves the idea open.
              if (!sentDraft(message.body, dreamed.prompt)) return;
              acceptDream.mutate({
                id: dreamed.id,
                action: "accept",
                token: dreamed.token,
                option: null,
                language: language(),
              });
            }}
            placeholder={tr(
              "Argos에게 말하기. 메모만 남겨도 알아서 정리해요",
              "Talk to Argos. A quick note is fine too",
            )}
            historyChars={
              conversation
                ? [conversation.root, ...conversation.replies].reduce(
                    (n, m) => n + m.body.length,
                    0,
                  )
                : 0
            }
          />
        </div>
      )}
    </div>
  );
}

/** Whether a sent message still carries a drafted prompt (spacing aside), so editing
 * around it counts but replacing it does not. */
export function sentDraft(
  body: string,
  prompt: string | null | undefined,
): boolean {
  const plain = (s: string) => s.replace(/\s+/g, " ").trim();
  const want = plain(prompt ?? "");
  return want !== "" && plain(body).includes(want);
}

function Legend({ swatch, children }: { swatch: string; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <i className={`h-2 w-3.5 rounded-[3px] ${swatch}`} />
      {children}
    </span>
  );
}

// --- deadlines ----------------------------------------------------------------

/** The due tasks the backend sends (overdue and the next few days), split. */
export function splitDue(due: Task[], now: Date) {
  const overdue = due.filter((x) => dday(x.due_at ?? "", now) < 0);
  return { upcoming: due.filter((x) => !overdue.includes(x)), overdue };
}

const SHOWN = 5;

/** The first few rows, the rest behind "N개 더 보기". */
export function Capped<T>({
  items,
  render,
}: {
  items: T[];
  render: (item: T) => ReactNode;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? items : items.slice(0, SHOWN);
  return (
    <>
      {shown.map(render)}
      {items.length > SHOWN && (
        <button
          type="button"
          className="cursor-pointer self-start text-[12.5px] text-text-3 underline underline-offset-[3px] hover:text-ink"
          onClick={() => setAll(!all)}
        >
          {all
            ? tr("접기", "Show less")
            : tt`${items.length - SHOWN}개 더 보기`}
        </button>
      )}
    </>
  );
}
