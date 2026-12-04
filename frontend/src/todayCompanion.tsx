import {
  type ReactNode,
  type RefObject,
  useEffect,
  useRef,
  useState,
} from "react";
import { Link, useSearchParams } from "react-router";
import {
  type Channel,
  type InboxItem,
  type Localized,
  type Message,
  type Routines,
  type Suggestion,
  type Task,
  type TodayCompanion,
  useActOnSuggestion,
  useCheckRoutine,
  useDreamNow,
  useForgetMemory,
  usePostMessage,
  useUndoTodayAction,
} from "./api";
import { CheckButton, useCompleteTask } from "./complete";
import { dday, fmt, relativeDue } from "./dates";
import { MessageItem } from "./feed";
import { language, t, tr } from "./i18n";
import {
  CalendarIcon,
  CheckIcon,
  ChevronDownIcon,
  ClockIcon,
  DogIcon,
  EyeIcon,
  InboxIcon,
  PlusIcon,
  RepeatIcon,
  SparkIcon,
  UndoIcon,
} from "./icons";
import { btn, Chip, card, DdayBadge, ErrorText } from "./ui";

type Ribbon = TodayCompanion["ribbon"];
type Block = Ribbon["blocks"][number];

/** The sentence in the UI language. */
export const loc = (text: Localized) =>
  language() === "en" ? text.en : text.ko;

const hm = (minute: number) =>
  `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;

/** Where a minute sits on the ribbon, 0–100. */
export function ribbonPercent(ribbon: Ribbon, minute: number): number {
  const span = ribbon.end - ribbon.start;
  return Math.min(100, Math.max(0, ((minute - ribbon.start) / span) * 100));
}

/** The line above the ribbon: what is on now, or what comes next and how soon. */
export function nextEventText(ribbon: Ribbon): string {
  const events = ribbon.blocks.filter((b) => b.kind === "event");
  const current = events.find(
    (b) => b.start <= ribbon.now && ribbon.now < b.end,
  );
  if (current)
    return t(
      `지금 ${current.title} 중, ${current.end - ribbon.now}분 남았어요`,
      `${current.title} now, ${current.end - ribbon.now} min left`,
    );
  const next = events.find((b) => b.start > ribbon.now);
  if (!next) return t("남은 일정이 없어요", "Nothing else scheduled");
  const wait = next.start - ribbon.now;
  const left =
    wait >= 60
      ? t(
          `${Math.floor(wait / 60)}시간 ${wait % 60}분`,
          `${Math.floor(wait / 60)}h ${wait % 60}m`,
        )
      : t(`${wait}분`, `${wait} min`);
  return t(
    `다음은 ${hm(next.start)} ${next.title}, ${left} 남았어요`,
    `Next: ${next.title} at ${hm(next.start)}, in ${left}`,
  );
}

/** Scrolls to a proposal card and puts focus on its first button. */
function goToSuggestion(id: string) {
  const el = document.getElementById(`suggest-${id}`);
  if (!el) return;
  el.scrollIntoView?.({ block: "center", behavior: "smooth" });
  el.querySelector<HTMLElement>("[data-act]")?.focus({ preventScroll: true });
}

// --- section header -----------------------------------------------------------------

function SectionHead({
  id,
  icon,
  title,
  count,
  hint,
  hot = false,
  action,
}: {
  id: string;
  icon: ReactNode;
  title: string;
  count?: number;
  hint: string;
  hot?: boolean;
  action?: ReactNode;
}) {
  const tone = hot ? "bg-ink text-on-dark" : "bg-inset text-text-2";
  return (
    <header className="mb-3.5 flex items-center gap-2.5">
      <span
        className={`inline-flex size-[30px] shrink-0 items-center justify-center rounded-full ${tone}`}
      >
        {icon}
      </span>
      <h2
        id={id}
        className="m-0 text-[17px] font-medium tracking-[-0.02em] text-ink"
      >
        {title}
      </h2>
      {count !== undefined && (
        <span
          className={`min-w-6 rounded-full px-2 py-px text-center font-mono text-[12px] font-medium ${tone}`}
        >
          {count}
        </span>
      )}
      <span className="ml-auto text-right text-[12.5px] text-meta max-md:hidden">
        {hint}
      </span>
      {action}
    </header>
  );
}

// --- 1. briefing ----------------------------------------------------------------------

export function DayRibbon({ ribbon }: { ribbon: Ribbon }) {
  const left = (m: number) => `${ribbonPercent(ribbon, m)}%`;
  const width = (b: Block) =>
    `${ribbonPercent(ribbon, b.end) - ribbonPercent(ribbon, b.start)}%`;
  const ticks = [9, 12, 15, 18, 21].map((h) => h * 60);
  const showNow = ribbon.now > ribbon.start && ribbon.now < ribbon.end;
  return (
    <div className="mt-3 overflow-x-auto [scrollbar-width:none]">
      <div className="relative h-[78px] min-w-[620px]">
        <div className="absolute inset-x-0 top-[22px] bottom-[22px] rounded-xl bg-inset shadow-[inset_0_0_0_1px_var(--line-soft)]" />
        {ribbon.blocks.map((b) => {
          const span = `${hm(b.start)}~${hm(b.end)}`;
          const style = { left: left(b.start), width: width(b) };
          const base =
            "absolute top-[22px] flex h-[34px] items-center gap-1 overflow-hidden rounded-[10px] text-[12px] font-medium whitespace-nowrap";
          if (b.kind === "suggestion")
            return (
              <button
                key={`s-${b.suggestion_id}`}
                type="button"
                title={t(
                  `${span} 비는 ${b.end - b.start}분: ${b.title} 시작 제안`,
                  `${span} free ${b.end - b.start} min: start ${b.title}`,
                )}
                className={`${base} cursor-pointer border-[1.5px] border-dashed border-step-3 bg-card px-2 text-text hover:border-ink`}
                style={style}
                onClick={() =>
                  b.suggestion_id && goToSuggestion(b.suggestion_id)
                }
              >
                <SparkIcon size={13} />
                {t(`${b.end - b.start}분`, `${b.end - b.start}m`)}
              </button>
            );
          const past = b.end <= ribbon.now;
          const fromSuggestion = Boolean(b.suggestion_id);
          return (
            <div
              key={`e-${b.event_id}-${b.start}`}
              title={`${span} ${b.title}`}
              className={`${base} ${
                past
                  ? "bg-step-2"
                  : fromSuggestion
                    ? "border-[1.5px] border-ink bg-card px-2 text-text"
                    : "bg-step-4 px-2 text-on-dark"
              }`}
              style={style}
            >
              {!past && <span className="truncate">{b.title}</span>}
            </div>
          );
        })}
        {showNow && (
          <div
            className="absolute top-3.5 bottom-3.5 w-0.5 rounded-sm bg-ink"
            style={{ left: left(ribbon.now) }}
          >
            <span className="absolute -top-4 left-1/2 -translate-x-1/2 text-[11px] font-medium whitespace-nowrap text-ink">
              {tr("지금", "Now")}
            </span>
          </div>
        )}
        {ticks.map((m, i) => (
          <span
            key={m}
            className={`absolute bottom-0 font-mono text-[10.5px] text-meta ${
              i === 0
                ? ""
                : i === ticks.length - 1
                  ? "-translate-x-full"
                  : "-translate-x-1/2"
            }`}
            style={{ left: left(m) }}
          >
            {hm(m).slice(0, 2)}
          </span>
        ))}
      </div>
    </div>
  );
}

type TileKey = "due" | "over" | "routine" | "inbox";

export function Tiles({
  upcoming,
  overdue,
  routines,
  inbox,
  inboxChannel,
  byId,
  now,
}: {
  upcoming: Task[];
  overdue: Task[];
  routines: Routines | undefined;
  inbox: InboxItem[];
  inboxChannel: Channel | undefined;
  byId: Map<string, Channel>;
  now: Date;
}) {
  const [open, setOpen] = useState<TileKey | null>(null);
  const completion = useCompleteTask();
  const check = useCheckRoutine();
  const scheduled = routines?.routines.filter((r) => r.scheduled) ?? [];
  const done = scheduled.filter((r) => r.done).length;
  const streak = Math.max(0, ...scheduled.map((r) => r.streak));
  const first = upcoming[0];

  const tile = (
    key: TileKey,
    icon: ReactNode,
    label: string,
    value: ReactNode,
    hint: string,
    warn = false,
  ) => (
    <button
      type="button"
      aria-expanded={open === key}
      aria-controls={`tile-${key}`}
      onClick={() => setOpen(open === key ? null : key)}
      className={`flex min-w-0 cursor-pointer flex-col gap-[3px] rounded-2xl border px-3.5 pt-[11px] pb-3 text-left ${
        open === key
          ? "border-ink bg-card"
          : "border-line-soft bg-inset hover:border-line"
      }`}
    >
      <span className="flex items-center gap-1.5 text-[12px] text-text-3">
        {icon}
        {label}
        <span
          className={`ml-auto text-meta transition-transform ${open === key ? "rotate-180" : ""}`}
        >
          <ChevronDownIcon size={14} />
        </span>
      </span>
      <span
        className={`flex min-w-0 items-center gap-1.5 overflow-hidden text-[14px] font-medium whitespace-nowrap max-md:flex-wrap max-md:whitespace-normal ${warn ? "text-danger" : "text-ink"}`}
      >
        {value}
      </span>
      <span className="truncate text-[12px] text-meta">{hint}</span>
    </button>
  );

  const taskRow = (x: Task) => (
    <li
      key={x.id}
      className={`flex items-center gap-2.5 border-b border-line-soft py-2 text-[13.5px] last:border-b-0 ${completion.pending.has(x.id) ? "completing" : ""}`}
    >
      <DdayBadge days={dday(x.due_at ?? "", now)} />
      <Link
        to={`/c/${x.channel_id}/kanban?task=${x.id}`}
        className="min-w-0 grow truncate text-text hover:text-ink"
      >
        {x.title}{" "}
        <span className="text-[12.5px] text-meta">
          {byId.get(x.channel_id)?.name ?? ""} ·{" "}
          {relativeDue(x.due_at ?? "", now)}
        </span>
      </Link>
      <CheckButton
        size={22}
        checked={completion.pending.has(x.id)}
        label={t(`${x.title} 완료 처리`, `Mark ${x.title} done`)}
        onClick={() => completion.complete(x)}
      />
    </li>
  );

  const list = (key: TileKey, children: ReactNode, empty: string) =>
    open === key && (
      <ul
        id={`tile-${key}`}
        className="m-0 mt-2 list-none rounded-2xl border border-line-soft px-4 py-1.5"
      >
        {children ?? <li className="py-2 text-[13px] text-meta">{empty}</li>}
      </ul>
    );

  return (
    <>
      <div className="mt-3.5 grid grid-cols-4 gap-2 max-md:grid-cols-2">
        {tile(
          "due",
          <ClockIcon size={14} />,
          tr("다가오는 마감", "Upcoming"),
          first ? (
            <>
              <DdayBadge days={dday(first.due_at ?? "", now)} />
              <span className="truncate">{first.title}</span>
            </>
          ) : (
            tr("없음", "None")
          ),
          upcoming.length > 1
            ? t(
                `그 뒤로 ${upcoming.length - 1}개 더`,
                `${upcoming.length - 1} more after it`,
              )
            : t("가까운 마감이 없어요", "Nothing else soon"),
        )}
        {tile(
          "over",
          <CalendarIcon size={14} />,
          tr("지난 마감", "Past due"),
          t(`${overdue.length}개`, `${overdue.length}`),
          overdue[0]
            ? t(
                `가장 오래된 건 ${overdue[0].title}`,
                `Oldest: ${overdue[0].title}`,
              )
            : t("밀린 마감이 없어요", "Nothing overdue"),
          overdue.length > 0,
        )}
        {tile(
          "routine",
          <RepeatIcon size={14} />,
          tr("루틴", "Routines"),
          <>
            <span>
              {done} / {scheduled.length}
            </span>
            <span aria-hidden="true" className="inline-flex gap-[3px]">
              {scheduled.slice(0, 6).map((r, i) => (
                <i
                  key={r.id}
                  className={`h-[5px] w-3.5 rounded-full ${i < done ? "bg-ink" : "bg-step-2"}`}
                />
              ))}
            </span>
          </>,
          streak > 0
            ? t(`${streak}일째 이어 가는 중`, `${streak}-day streak`)
            : t("오늘 시작해 봐요", "Start one today"),
        )}
        {tile(
          "inbox",
          <InboxIcon size={14} />,
          tr("인박스", "Inbox"),
          t(`메모 ${inbox.length}개`, `${inbox.length} notes`),
          inbox[0] ? inbox[0].raw_text : t("비어 있어요", "Empty"),
        )}
      </div>
      {list(
        "due",
        upcoming.length ? upcoming.map(taskRow) : null,
        t("가까운 마감이 없어요.", "No deadlines soon."),
      )}
      {list(
        "over",
        overdue.length ? overdue.map(taskRow) : null,
        t("지난 마감이 없어요.", "Nothing past due."),
      )}
      {list(
        "routine",
        scheduled.length
          ? scheduled.map((r) => (
              <li
                key={r.id}
                className="flex items-center gap-2.5 border-b border-line-soft py-2 text-[13.5px] last:border-b-0"
              >
                <CheckButton
                  size={22}
                  checked={r.done}
                  label={r.title}
                  onClick={() =>
                    routines &&
                    check.mutate({
                      id: r.id,
                      day: routines.today,
                      done: !r.done,
                    })
                  }
                />
                <span className="min-w-0 grow truncate">{r.title}</span>
              </li>
            ))
          : null,
        t("오늘 할 루틴이 없어요.", "No routines today."),
      )}
      {list(
        "inbox",
        inbox.length
          ? inbox.slice(0, 6).map((item) => (
              <li
                key={item.id}
                className="flex items-center gap-2.5 border-b border-line-soft py-2 text-[13.5px] last:border-b-0"
              >
                <span className="min-w-0 grow truncate">
                  {item.raw_text}{" "}
                  <span className="text-[12.5px] text-meta">
                    {fmt(item.created_at, "M/d HH:mm")}
                  </span>
                </span>
                {inboxChannel && (
                  <Link
                    to={`/c/${inboxChannel.id}`}
                    className={`${btn.ghost} h-[30px] text-[12.5px]`}
                  >
                    {tr("정리하기", "Sort")}
                  </Link>
                )}
              </li>
            ))
          : null,
        t("인박스가 비었어요.", "The inbox is empty."),
      )}
    </>
  );
}

// --- 2. what Argos already did --------------------------------------------------------

export function DidSection({
  actions,
}: {
  actions: TodayCompanion["autonomous_actions"];
}) {
  const undo = useUndoTodayAction();
  return (
    <section aria-labelledby="did-h" className="mt-11 max-md:mt-9">
      <SectionHead
        id="did-h"
        icon={<CheckIcon size={16} />}
        title={tr("먼저 해 둔 일", "Done for you")}
        count={actions.length}
        hint={tr(
          "마음에 안 들면 되돌리면 돼요",
          "Undo anything you don't like",
        )}
      />
      <ul className={`${card} m-0 list-none px-5 py-0.5`}>
        {actions.length === 0 && (
          <li className="py-3.5 text-[13.5px] text-meta">
            {tr(
              "지난 하루 동안 Argos가 혼자 한 일은 없어요.",
              "Argos hasn't changed anything on its own in the last day.",
            )}
          </li>
        )}
        {actions.map((a) => (
          <li
            key={a.id}
            className="flex items-center gap-3 border-b border-line-soft py-3.5 last:border-b-0"
          >
            <span
              className={`inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-inset shadow-[inset_0_0_0_1px_var(--line-soft)] ${a.undone ? "text-hash" : "text-text-2"}`}
            >
              <CheckIcon size={13} />
            </span>
            <span
              className={`min-w-0 grow ${a.undone ? "text-meta line-through" : "text-text"}`}
            >
              {a.href ? (
                <Link to={a.href} className="hover:text-ink">
                  {loc(a.text)}
                </Link>
              ) : (
                loc(a.text)
              )}
              <span className="block text-[12px] text-meta no-underline">
                {loc(a.source)}
              </span>
            </span>
            {a.undone ? (
              <span role="status" className="text-[13px] text-text-2">
                {tr("되돌렸어요", "Undone")}
              </span>
            ) : (
              a.undoable && (
                <button
                  type="button"
                  className={`${btn.ghost} h-[30px] text-[12.5px]`}
                  disabled={undo.isPending}
                  onClick={() => undo.mutate(a.id)}
                >
                  <UndoIcon size={14} />
                  {tr("되돌리기", "Undo")}
                </button>
              )
            )}
          </li>
        ))}
      </ul>
      <ErrorText error={undo.error} />
    </section>
  );
}

// --- 3. proposals -------------------------------------------------------------------------

export function AskSection({
  suggestions,
  byId,
  now,
  onDraft,
}: {
  suggestions: Suggestion[];
  byId: Map<string, Channel>;
  now: Date;
  /** A dream idea's main button: put its prompt in the #today composer for the user
   * to read and send (the idea is accepted once it is sent). */
  onDraft?: (s: Suggestion) => void;
}) {
  const act = useActOnSuggestion();
  const dream = useDreamNow();
  const pending = suggestions.filter((s) => s.state === "pending").length;
  const send = (
    s: Suggestion,
    action: "accept" | "dismiss" | "undo",
    option?: string,
  ) => {
    // A model-written prompt is never sent unseen: it goes to the composer first.
    if (s.source === "dream" && action === "accept") return onDraft?.(s);
    act.mutate({
      id: s.id,
      action,
      token: s.token,
      option: option ?? null,
      language: language(),
    });
  };

  return (
    <section aria-labelledby="ask-h" className="mt-11 max-md:mt-9">
      <SectionHead
        id="ask-h"
        icon={<SparkIcon size={16} />}
        title={tr("같이 정할 일", "Let's decide")}
        count={pending}
        hint={
          pending
            ? tr("답을 기다리고 있어요", "Waiting for your answer")
            : tr("모두 정했어요", "All decided")
        }
        hot={pending > 0}
        action={
          <button
            type="button"
            className={`${btn.ghost} h-[30px] shrink-0 text-[12.5px]`}
            disabled={dream.isPending}
            onClick={() => dream.mutate(undefined)}
          >
            <SparkIcon size={14} />
            {dream.isPending
              ? tr("생각하는 중…", "Thinking…")
              : tr("새로 생각해보기", "Think of new ideas")}
          </button>
        }
      />
      {suggestions.length === 0 ? (
        <p className={`${card} m-0 px-5 py-4 text-[13.5px] text-meta`}>
          {tr("지금은 정할 일이 없어요.", "Nothing to decide right now.")}
        </p>
      ) : (
        <ul className="m-0 grid list-none grid-cols-2 items-start gap-3 p-0 max-md:grid-cols-1">
          {suggestions.map((s, i) => (
            <SuggestionCard
              key={s.id}
              s={s}
              lead={i === 0}
              channel={s.channel_id ? byId.get(s.channel_id) : undefined}
              now={now}
              busy={act.isPending}
              onAct={(action, option) => send(s, action, option)}
            />
          ))}
        </ul>
      )}
      <ErrorText error={act.error} />
      <ErrorText error={dream.error} />
      {dream.data && !dream.isPending && dream.data.created === 0 && (
        <p role="status" className="m-0 mt-2 text-[12.5px] text-meta">
          {dream.data.model_ready
            ? tr("새로 떠오른 제안이 없어요.", "No new ideas this time.")
            : tr(
                "생각할 모델이 없어요. 설정 → 모델에서 인박스 분류 모델을 골라 주세요.",
                "No model to think with. Pick an inbox classifier model in Settings → Models.",
              )}
        </p>
      )}
    </section>
  );
}

function SuggestionCard({
  s,
  lead,
  channel,
  now,
  busy,
  onAct,
}: {
  s: Suggestion;
  lead: boolean;
  channel: Channel | undefined;
  now: Date;
  busy: boolean;
  onAct: (action: "accept" | "dismiss" | "undo", option?: string) => void;
}) {
  const done = s.state === "accepted";
  const border = done
    ? "border-line-soft shadow-sm"
    : lead
      ? "border-[1.5px] border-ink shadow-raised"
      : "border-line shadow-raised";
  return (
    <li
      id={`suggest-${s.id}`}
      className={`rounded-3xl border bg-card ${border} ${
        lead
          ? "col-span-2 px-6 py-[22px] max-md:col-span-1 max-md:p-4"
          : "px-5 pt-[18px] pb-5 max-md:p-4"
      }`}
    >
      <div className="mb-2.5 flex flex-wrap items-center gap-1.5">
        {s.source === "dream" && (
          <span className="inline-flex items-center gap-1 rounded-full border border-line-soft px-2 py-px text-[11.5px] font-medium text-text-2">
            <SparkIcon size={12} />
            {tr("Argos 제안", "Dreamed")}
          </span>
        )}
        {s.due_at && <DdayBadge days={dday(s.due_at, now)} />}
        {channel && <Chip>{channel.name}</Chip>}
        {s.chips
          .filter((c) => !channel || c.ko !== channel.name)
          .map((c) => (
            <Chip key={c.ko}>{loc(c)}</Chip>
          ))}
      </div>
      <h3
        className={`m-0 leading-[1.45] font-medium text-ink ${lead ? "text-[19px] max-md:text-[17px]" : "text-[16px]"}`}
      >
        {loc(s.title)}
      </h3>
      {!done && loc(s.reason) && (
        <p className="m-0 mt-1.5 max-w-[62ch] text-[13px] text-text-3">
          {loc(s.reason)}
        </p>
      )}
      {done ? (
        <div
          role="status"
          className="mt-4 flex flex-wrap items-center gap-2 text-[13px] text-text-2"
        >
          <span className="text-ink">
            <CheckIcon size={16} />
          </span>
          {s.result ? loc(s.result) : tr("정했어요", "Done")}
          {s.undoable && (
            <button
              type="button"
              className={`${btn.ghost} h-[30px] text-[12.5px]`}
              disabled={busy}
              onClick={() => onAct("undo")}
            >
              {tr("되돌리기", "Undo")}
            </button>
          )}
        </div>
      ) : (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          {s.options.map((o, i) => {
            const style = lead && i === 0 ? btn.cta : btn.outline;
            return s.href ? (
              <Link key={o.key} to={s.href} className={style} data-act>
                {loc(o.label)}
              </Link>
            ) : (
              <button
                key={o.key}
                type="button"
                data-act
                className={style}
                disabled={busy}
                onClick={() => onAct("accept", o.key)}
              >
                {loc(o.label)}
              </button>
            );
          })}
          <button
            type="button"
            className={btn.ghost}
            disabled={busy}
            onClick={() => onAct("dismiss")}
          >
            {lead ? tr("오늘은 안 해요", "Not today") : tr("넘기기", "Skip")}
          </button>
        </div>
      )}
    </li>
  );
}

// --- 4. what Argos remembers ------------------------------------------------------------

export function KnowsSection({
  memories,
}: {
  memories: TodayCompanion["memories"];
}) {
  const forget = useForgetMemory();
  return (
    <section aria-labelledby="knows-h" className="mt-11 max-md:mt-9">
      <SectionHead
        id="knows-h"
        icon={<EyeIcon size={16} />}
        title={tr("이렇게 본 이유", "Why Argos thinks so")}
        hint={tr(
          "Argos가 기억하는 것, 틀리면 지워 주세요",
          "What Argos remembers. Remove anything wrong",
        )}
      />
      <div className="rounded-3xl border border-line-soft bg-inset px-[22px] py-[18px]">
        {memories.length === 0 ? (
          <p className="m-0 text-[14px] text-text-3">
            {tr(
              "아직 기억해 둔 게 없어요. 대화에서 “기억해 줘”라고 하면 여기에 보여요.",
              "Nothing remembered yet. Say “remember this” in a chat and it shows up here.",
            )}
          </p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2.5 p-0">
            {memories.map((m) => (
              <li key={m.id} className="flex items-start gap-3">
                <p className="m-0 min-w-0 grow text-[14.5px] text-text">
                  {m.text}
                </p>
                <button
                  type="button"
                  className={`${btn.ghost} h-[30px] text-[12.5px]`}
                  disabled={forget.isPending}
                  onClick={() => forget.mutate(m.id)}
                >
                  {tr("잊어 줘", "Forget")}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <ErrorText error={forget.error} />
    </section>
  );
}

// --- the main chat (#today) -----------------------------------------------------------

const QUICK = [
  () => tr("오늘 일정 다시 짜 줘", "Re-plan my day"),
  () => tr("이번 주 마감만 보여 줘", "Show this week's deadlines"),
  () => tr("인박스 메모 정리하자", "Let's sort the inbox"),
];

const SESSION_KEY = "argos-today-session";

/** The #today conversation open on Today: `?session=` first, else the one kept from the
 * last visit, so a reload or coming home brings the main chat back. */
export function useTodaySession(): [
  string | null,
  (id: string | null) => void,
  (id: string) => void,
] {
  const [params, setParams] = useSearchParams();
  let kept: string | null = null;
  try {
    kept = localStorage.getItem(SESSION_KEY);
  } catch {
    // private mode: the URL alone carries it
  }
  const set = (id: string | null) => {
    keepTodaySession(id);
    const next = new URLSearchParams(params);
    if (id) next.set("session", id);
    else next.delete("session");
    setParams(next);
  };
  // A conversation that is gone: forget only that id, so a bad link leaves the kept one.
  const drop = (id: string) => {
    if (kept === id) keepTodaySession(null);
    if (params.get("session") !== id) return;
    const next = new URLSearchParams(params);
    next.delete("session");
    setParams(next, { replace: true });
  };
  return [params.get("session") ?? kept, set, drop];
}

/** Remember (or forget) the #today conversation for the next visit. A `?session=` link
 * is kept only once its thread loads as #today, so a bad link never replaces it. */
export function keepTodaySession(id: string | null) {
  try {
    if (id) localStorage.setItem(SESSION_KEY, id);
    else localStorage.removeItem(SESSION_KEY);
  } catch {
    // the URL still has it for this visit
  }
}

/** Sends into the #today main chat: a reply in the open conversation, or a new one
 * (`onStarted` gets its root). */
export function useSendToday(
  channel: Channel | undefined,
  root: Message | undefined,
  onStarted: (message: Message) => void,
) {
  const post = usePostMessage();
  const send = (body: string) => {
    if (!channel) return;
    post.mutate(
      root
        ? { channelId: channel.id, body, thread_root_id: root.id }
        : { channelId: channel.id, body, agent_session: true },
      { onSuccess: (message) => !root && onStarted(message) },
    );
  };
  return { send, post };
}

/** One-tap starters: they send at once, into the open conversation or a new one. */
export function QuickChips({
  channel,
  root,
  onStarted,
  disabled = false,
}: {
  channel: Channel;
  root: Message | undefined;
  onStarted: (message: Message) => void;
  /** Hold sending while the open conversation is still loading. */
  disabled?: boolean;
}) {
  const { send, post } = useSendToday(channel, root, onStarted);
  return (
    <div className="flex gap-1.5 overflow-x-auto px-8 pt-2 [scrollbar-width:none] max-md:px-4">
      {QUICK.map((label) => (
        <button
          key={label()}
          type="button"
          disabled={disabled || post.isPending}
          className="h-[30px] shrink-0 cursor-pointer rounded-full border border-line-soft bg-card px-3 text-[12.5px] whitespace-nowrap text-text-2 hover:border-line hover:text-ink disabled:opacity-50"
          onClick={() => send(label())}
        >
          {label()}
        </button>
      ))}
      <ErrorText error={post.error} />
    </div>
  );
}

/** The open #today conversation, inline under the briefing: the same message rows as a
 * channel chat (streaming answers, tool steps, approvals). New replies scroll into view;
 * opening the page does not, so the briefing stays first. */
export function TodayConversation({
  channel,
  root,
  replies,
  scroller,
  onNew,
}: {
  channel: Channel;
  root: Message;
  replies: Message[];
  scroller: RefObject<HTMLDivElement | null>;
  onNew: () => void;
}) {
  const last = replies.at(-1)?.id ?? root.id;
  const seen = useRef(last);
  useEffect(() => {
    if (seen.current === last) return;
    seen.current = last;
    const el = scroller.current;
    el?.scrollTo?.({ top: el.scrollHeight, behavior: "smooth" });
  }, [last, scroller]);
  return (
    <section aria-labelledby="chat-h" className="mt-11 max-md:mt-9">
      <SectionHead
        id="chat-h"
        icon={<DogIcon size={16} />}
        title={tr("Argos와 대화", "Talking with Argos")}
        hint={tr(
          "기본 채팅 모델 · Argos의 기억",
          "Default chat model · Argos's memory",
        )}
      />
      <div className="mb-3 -mt-1 flex justify-end">
        <button type="button" className={btn.outline} onClick={onNew}>
          <PlusIcon size={14} />
          {tr("새 대화", "New conversation")}
        </button>
      </div>
      <div className="flex flex-col gap-5">
        <MessageItem message={root} channel={channel} inlineReplies={false} />
        <div className="h-px bg-line-soft" />
        {replies.map((m) => (
          <MessageItem key={m.id} message={m} channel={channel} />
        ))}
      </div>
    </section>
  );
}
