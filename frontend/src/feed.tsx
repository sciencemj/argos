import {
  type FormEvent,
  type KeyboardEvent,
  type Ref,
  useEffect,
  useRef,
  useState,
} from "react";
import { useSearchParams } from "react-router";
import { useLive } from "./agentStream";
import { AgentAvatar, agentInfo } from "./agents";
import {
  type Channel,
  cancelRun,
  DEFAULT_ASSISTANT,
  type Message,
  useAgentSettings,
  useAgentSkills,
  useAgents,
  useChannels,
  useConvertMessage,
  useMessages,
  usePinMessage,
  usePostMessage,
} from "./api";
import {
  AttachmentList,
  canSend,
  DraftChips,
  pastedFiles,
  useAttachmentDrafts,
  useFileDrop,
} from "./attachments";
import {
  ApprovalCard,
  DebateCard,
  EventRefCard,
  SuggestionCard,
  TaskRefCard,
} from "./cards";
import { useCompleteTask } from "./complete";
import {
  AgentBadge,
  ContextRing,
  ModelPicker,
  PermissionSelect,
} from "./composerBar";
import { fmt, localInputToIso } from "./dates";
import { t, tr, tt } from "./i18n";
import {
  ArrowUpIcon,
  CalendarIcon,
  CheckIcon,
  DogIcon,
  ExpandIcon,
  KanbanIcon,
  PaperclipIcon,
  PinIcon,
} from "./icons";
import { LmsNoticeCard } from "./lmsNotice";
import { Markdown } from "./markdown";
import { PawTrail } from "./paws";
import { ToolSteps } from "./toolSteps";
import { btn, card, Dialog, ErrorText, field, label, popover } from "./ui";

const COMMANDS = [
  { name: "/task", usage: tr("제목 [날짜] [시간] — 할 일") },
  { name: "/event", usage: tr("제목 날짜 [시작-끝] — 일정") },
  { name: "/note", usage: tr("내용 — 공부 노트") },
  { name: "/ask", usage: tr("질문 — 기본 에이전트에게") },
  { name: "/job", usage: tr("@claude|@codex 할 일 [--dir 경로] — 코딩 잡") },
  { name: "/debate", usage: tr("@a @b 주제 [--mode] [--rounds N] — 토론") },
];
const SLASH = COMMANDS.map((c) => c.name);

export function useOpenThread() {
  const [params, setParams] = useSearchParams();
  /** `wide`: the thread takes the feed's place ("넓게 보기") in one click. */
  return (id: string, wide = false) => {
    const next = new URLSearchParams(params);
    next.delete("task");
    next.set("thread", id);
    if (wide) next.set("wide", "1");
    else next.delete("wide");
    setParams(next);
  };
}

/** The feed's reading column: centered on wide screens, header and input line up with it. */
export const FEED_COLUMN = "mx-auto w-full max-w-[960px]";

/** Channel feed: messages are the input layer, the cards show the objects (PLAN P4).
 * In a DM, `sessionId` is the conversation shown and `pickedSession` the one the user
 * chose to continue (otherwise the server picks the current or a fresh one). */
export function Feed({
  channel,
  sessionId,
  pickedSession,
}: {
  channel: Channel;
  sessionId?: string;
  pickedSession?: string;
}) {
  const channels = useChannels();
  const messages = useMessages(
    channel.id,
    channel.kind === "system" && channel.name === "inbox",
    sessionId,
  );
  const scroller = useRef<HTMLDivElement>(null);
  const openThread = useOpenThread();
  const pages = messages.data?.pages ?? [];
  const items = [...pages].reverse().flatMap((p) => p.items);
  const pinned = items.filter((m) => m.pinned);
  const lastId = items.at(-1)?.id;

  // Follow the conversation: jump to the newest message when one arrives.
  useEffect(() => {
    if (lastId)
      scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [lastId]);

  return (
    <>
      {pinned.length > 0 && (
        <div className={`${FEED_COLUMN} mb-2 px-8 max-md:px-4`}>
          <div className="flex items-center gap-2 overflow-hidden rounded-full border border-line-soft bg-card px-4 py-2 text-[12.5px] text-text-3">
            <PinIcon size={13} />
            <span className="truncate">
              {pinned.map((m) => m.body).join(" · ")}
            </span>
          </div>
        </div>
      )}
      <section
        ref={scroller}
        aria-label={tr("메시지")}
        className="flex min-h-0 grow flex-col overflow-y-auto"
      >
        <div
          className={`${FEED_COLUMN} flex grow flex-col gap-[26px] px-8 max-md:px-4 pt-2 pb-[18px]`}
        >
          <div className="grow" />
          {messages.hasNextPage && (
            <button
              type="button"
              className={`${btn.ghost} self-center`}
              onClick={() => void messages.fetchNextPage()}
            >
              {tr("이전 메시지 더 보기")}
            </button>
          )}
          {messages.isSuccess &&
            items.length === 0 &&
            (channel.kind === "dm" ? (
              <div className="text-[13px] text-text-3">
                {tr("새 대화예요. 이전 대화는 위에서 고를 수 있어요.")}
              </div>
            ) : (
              <div className="text-[13px] text-text-3">
                {channel.name === "inbox" ? tr("내 공간") : `#${channel.name}`}
                {tr(
                  "에 첫 메시지를 적어 보세요. 그냥 쓰면 Argos가 할 일·일정으로 정리해요.",
                )}
              </div>
            ))}
          {items.map((m) => (
            <MessageItem
              key={m.id}
              message={m}
              channel={
                channels.data?.channels.find((c) => c.id === m.channel_id) ??
                channel
              }
              onThread={openThread}
            />
          ))}
        </div>
      </section>
      <Composer channel={channel} sessionId={pickedSession} />
    </>
  );
}

function Author({ message }: { message: Message }) {
  if (message.author_type === "agent")
    return <AgentAvatar id={message.author_id} />;
  if (message.author_type === "system") {
    return (
      <div className="flex size-9 shrink-0 items-center justify-center rounded-full bg-step-5 text-on-dark">
        <DogIcon size={20} />
      </div>
    );
  }
  return (
    <div className="flex size-9 shrink-0 items-center justify-center rounded-full border border-line-soft bg-inset text-[12px] font-semibold text-text">
      {tr("나")}
    </div>
  );
}

export function MessageItem({
  message,
  channel,
  onThread,
  inlineReplies = true,
}: {
  message: Message;
  channel: Channel;
  onThread?: (id: string, wide?: boolean) => void;
  /** The thread panel lists replies itself, so it turns the inline answer cards off. */
  inlineReplies?: boolean;
}) {
  const system = message.author_type === "system";
  const agent =
    message.author_type === "agent" ? agentInfo(message.author_id) : null;
  const { inbox_item, task, event, approval, debate } = message.ref ?? {};
  return (
    <article className="group relative flex gap-3.5">
      <Author message={message} />
      <div className="flex min-w-0 grow flex-col gap-2.5">
        <div className="flex items-baseline gap-2">
          <span
            className="font-medium"
            style={{ color: agent?.text ?? "var(--ink)" }}
          >
            {message.author_id === DEFAULT_ASSISTANT
              ? (message.run?.model ?? tr("기본 채팅", "Default chat"))
              : agent
                ? agent.name
                : system
                  ? "Argos"
                  : tr("나")}
          </span>
          {(system || agent) && (
            <span className="rounded-full border border-line-soft px-[7px] text-[11px] text-meta">
              {message.author_id === DEFAULT_ASSISTANT
                ? tr("기본 채팅", "Default chat")
                : agent
                  ? tr("에이전트")
                  : tr("시스템")}
            </span>
          )}
          <span className="font-mono text-[11px] text-meta">
            {fmt(message.created_at, "HH:mm")}
          </span>
          {message.pinned && (
            <span className="text-meta" title={tr("고정됨")}>
              <PinIcon size={12} />
            </span>
          )}
          {message.coding && (
            <span className="rounded-full bg-inset px-2 py-px text-[11px] font-medium text-text-2">
              {tr("코딩")}
            </span>
          )}
        </div>
        {message.ref?.lms_notice ? (
          <LmsNoticeCard notice={message.ref.lms_notice} />
        ) : message.run ? (
          <AgentBody message={message} />
        ) : system || message.body.includes("```") ? (
          // Argos's own notes (the weekly review) and code or documents pasted for
          // review are Markdown.
          <div
            className={`select-text leading-[1.65] ${system ? "text-[14px] text-text-2" : "text-[15px] text-text"}`}
          >
            <Markdown text={message.body} />
          </div>
        ) : message.body ? (
          <div
            className={`select-text whitespace-pre-wrap ${system || agent ? "text-text-2" : "text-[15px] text-text"}`}
          >
            {message.body}
          </div>
        ) : null}
        {message.attachments && message.attachments.length > 0 && (
          <AttachmentList attachments={message.attachments} />
        )}
        {inlineReplies &&
          message.agent_replies &&
          message.agent_replies.length > 0 && (
            <div
              className={`grid gap-3 ${message.agent_replies.length > 1 ? "grid-cols-2" : "max-w-[640px] grid-cols-1"}`}
            >
              {message.agent_replies.map((r) => (
                <AgentReplyCard key={r.id} message={r} />
              ))}
            </div>
          )}
        {inbox_item && <SuggestionCard item={inbox_item} channel={channel} />}
        {task && <TaskRefCard task={task} />}
        {event && <EventRefCard event={event} />}
        {approval && <ApprovalCard approval={approval} />}
        {debate && (
          <DebateCard
            debate={debate}
            onThread={onThread ? () => onThread(message.id) : undefined}
          />
        )}
        {onThread && message.reply_count > 0 && (
          <div className="flex items-center gap-1.5 self-start">
            <button
              type="button"
              onClick={() => onThread(message.id)}
              className="cursor-pointer text-[12.5px] font-medium text-text-2 underline underline-offset-[3px]"
            >
              {t(
                `답글 ${message.reply_count}`,
                `${message.reply_count} ${message.reply_count === 1 ? "reply" : "replies"}`,
              )}
            </button>
            <button
              type="button"
              aria-label={tr("스레드 넓게 보기")}
              title={tr("스레드 넓게 보기")}
              // Phones already show the thread full screen.
              className="grid size-6 cursor-pointer place-items-center rounded-full text-text-3 hover:bg-inset hover:text-ink max-md:hidden"
              onClick={() => onThread(message.id, true)}
            >
              <ExpandIcon size={13} />
            </button>
          </div>
        )}
      </div>
      {onThread && <QuickActions message={message} onThread={onThread} />}
    </article>
  );
}

/** The run's state; while an agent works, paw prints walk beside what it is doing. */
function RunLabel({
  message,
  liveStatus,
}: {
  message: Message;
  liveStatus?: string;
}) {
  const text = runLabel(message, liveStatus);
  const working =
    message.run?.status === "running" || message.run?.status === "queued";
  return working ? (
    <PawTrail label={text.replace(/…$/, "")} />
  ) : (
    <span>{text}</span>
  );
}

function runLabel(message: Message, liveStatus?: string): string {
  const run = message.run;
  if (!run) return "";
  if (run.status === "queued")
    return tr("잡 대기 중 · 앞 잡이 끝나면 시작해요");
  if (run.status === "running") {
    return liveStatus && liveStatus !== "thinking"
      ? liveStatus
      : tr("입력 중…");
  }
  if (run.status === "cancelled") return tr("중단됨");
  if (run.status === "error") return tr("오류");
  const seconds = run.finished_at
    ? Math.max(
        1,
        Math.round(
          (Date.parse(run.finished_at) - Date.parse(run.started_at)) / 1000,
        ),
      )
    : null;
  return seconds ? tt`완료 · ${seconds}초` : tr("완료");
}

/** An agent's answer: live tokens while its run streams, the stored text after. */
function AgentBody({
  message,
  compact,
}: {
  message: Message;
  compact?: boolean;
}) {
  const live = useLive(message.id);
  const run = message.run;
  const running = run?.status === "running" || run?.status === "queued";
  const text = running ? (live?.text ?? "") : message.body;
  return (
    <div className="flex flex-col gap-1.5">
      {!compact && (
        <div className="flex items-center gap-2 text-[11.5px] text-meta">
          <RunLabel message={message} liveStatus={live?.status} />
          {running && run && (
            <CancelButton
              runId={run.id}
              name={agentInfo(message.author_id).name}
            />
          )}
        </div>
      )}
      <ToolSteps message={message} />
      {(text || running) && (
        <div className="text-[13.5px] leading-[1.65] text-text-2 select-text">
          <Markdown text={text} />
          {running && (
            <span className="ml-[3px] inline-block h-[15px] w-[2px] animate-pulse bg-ink align-[-2px]" />
          )}
        </div>
      )}
      {run?.status === "error" && run.error && (
        <p role="alert" className="m-0 text-[12.5px] text-danger">
          {run.error}
        </p>
      )}
      {run?.log && !running && (
        <details className="text-[12px] text-text-3">
          <summary className="cursor-pointer">
            {t(
              `작업 로그 ${run.log.split("\n").length}줄`,
              `Job log · ${run.log.split("\n").length} lines`,
            )}{" "}
            {run.workspace && (
              <span className="ml-2 font-mono text-meta">{run.workspace}</span>
            )}
          </summary>
          <pre className="mt-2 max-h-72 overflow-auto rounded-lg bg-inset p-2.5 select-text font-mono text-[11px] leading-[1.6] whitespace-pre-wrap text-text-2">
            {run.log}
          </pre>
        </details>
      )}
    </div>
  );
}

function CancelButton({ runId, name }: { runId: string; name: string }) {
  return (
    <button
      type="button"
      aria-label={tt`${name} 응답 중단`}
      onClick={() => void cancelRun(runId)}
      className="h-[26px] cursor-pointer rounded-full border border-line bg-card px-2.5 text-[11.5px] text-text-2 hover:text-ink"
    >
      {tr("중단")}
    </button>
  );
}

/** First-round answer under the message that called the agent (Main design cards). */
function AgentReplyCard({ message }: { message: Message }) {
  const agent = agentInfo(message.author_id);
  const live = useLive(message.id);
  const running =
    message.run?.status === "running" || message.run?.status === "queued";
  return (
    <div className={`${card} flex flex-col gap-2.5 px-[18px] py-4`}>
      <div className="flex items-center gap-2">
        <AgentAvatar id={message.author_id} size={24} />
        <span
          className="text-[13.5px] font-medium"
          style={{ color: agent.text }}
        >
          {message.author_id === DEFAULT_ASSISTANT
            ? (message.run?.model ?? agent.name)
            : agent.name}
        </span>
        <span className="grow" />
        <span className="text-[11.5px] text-meta">
          <RunLabel message={message} liveStatus={live?.status} />
        </span>
        {running && message.run && (
          <CancelButton runId={message.run.id} name={agent.name} />
        )}
      </div>
      <AgentBody message={message} compact />
    </div>
  );
}

/** Hover toolbar (Main design): ✅ done, 📅 to event, 🗂 to kanban, 📌 pin, thread. */
function QuickActions({
  message,
  onThread,
}: {
  message: Message;
  onThread: (id: string, wide?: boolean) => void;
}) {
  const pin = usePinMessage();
  const convert = useConvertMessage();
  const completion = useCompleteTask();
  const [eventOpen, setEventOpen] = useState(false);
  const ref = message.ref ?? {};
  const task = ref.task;
  const promotable = !ref.task && !ref.event && message.author_type === "user";
  const icon = btn.icon;

  return (
    <div
      role="toolbar"
      aria-label={tr("빠른 액션")}
      className="absolute -top-2 right-0 hidden gap-0.5 rounded-full border border-line-soft bg-card p-[3px] shadow-raised group-focus-within:flex group-hover:flex"
    >
      {task && task.status !== "done" && (
        <button
          type="button"
          aria-label={tr("완료")}
          className={icon}
          onClick={() => completion.complete(task)}
        >
          <CheckIcon />
        </button>
      )}
      {promotable && (
        <>
          <button
            type="button"
            aria-label={tr("일정으로")}
            className={icon}
            onClick={() => setEventOpen(true)}
          >
            <CalendarIcon />
          </button>
          <button
            type="button"
            aria-label={tr("칸반으로")}
            className={icon}
            onClick={() => convert.mutate({ id: message.id, kind: "task" })}
          >
            <KanbanIcon />
          </button>
        </>
      )}
      <button
        type="button"
        aria-label={message.pinned ? tr("고정 해제") : tr("고정")}
        aria-pressed={message.pinned}
        className={`${icon} ${message.pinned ? "text-ink" : ""}`}
        onClick={() => pin.mutate({ id: message.id, pinned: !message.pinned })}
      >
        <PinIcon />
      </button>
      <button
        type="button"
        className="h-8 cursor-pointer rounded-full px-2.5 text-[12px] text-text-3 hover:bg-inset hover:text-ink"
        onClick={() => onThread(message.id)}
      >
        {tr("스레드")}
      </button>
      <button
        type="button"
        aria-label={tr("스레드 넓게 보기")}
        title={tr("스레드 넓게 보기")}
        className={`${icon} max-md:hidden`}
        onClick={() => onThread(message.id, true)}
      >
        <ExpandIcon />
      </button>
      <EventFromMessage
        message={message}
        open={eventOpen}
        onClose={() => setEventOpen(false)}
      />
    </div>
  );
}

function EventFromMessage({
  message,
  open,
  onClose,
}: {
  message: Message;
  open: boolean;
  onClose: () => void;
}) {
  const convert = useConvertMessage();
  const suggested = (message.ref?.inbox_item?.suggestion_json ?? {}) as {
    title?: string;
  };
  const [title, setTitle] = useState(
    suggested.title ?? message.body.slice(0, 80),
  );
  const [allDay, setAllDay] = useState(false);
  const [day, setDay] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const when = allDay
      ? { start_date: day }
      : {
          starts_at: localInputToIso(start),
          ends_at: end ? localInputToIso(end) : null,
        };
    convert.mutate(
      { id: message.id, kind: "event", title: title.trim(), ...when },
      {
        onSuccess: onClose,
      },
    );
  };

  return (
    <Dialog open={open} onClose={onClose} title={tr("일정으로 만들기")}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <label className="flex flex-col gap-1">
          <span className={label}>{tr("제목")}</span>
          <input
            className={field}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            required
          />
        </label>
        <label className="flex items-center gap-2 text-[13px] text-text-2">
          <input
            type="checkbox"
            checked={allDay}
            onChange={(e) => setAllDay(e.target.checked)}
          />
          {tr("종일")}
        </label>
        {allDay ? (
          <label className="flex flex-col gap-1">
            <span className={label}>{tr("날짜")}</span>
            <input
              type="date"
              className={field}
              value={day}
              onChange={(e) => setDay(e.target.value)}
              required
            />
          </label>
        ) : (
          <div className="grid grid-cols-2 gap-3.5">
            <label className="flex flex-col gap-1">
              <span className={label}>{tr("시작")}</span>
              <input
                type="datetime-local"
                className={field}
                value={start}
                onChange={(e) => setStart(e.target.value)}
                required
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className={label}>{tr("끝 (선택)")}</span>
              <input
                type="datetime-local"
                className={field}
                value={end}
                onChange={(e) => setEnd(e.target.value)}
              />
            </label>
          </div>
        )}
        <ErrorText error={convert.error} />
        <div className="flex justify-end gap-2">
          <button type="button" className={btn.ghost} onClick={onClose}>
            {tr("취소")}
          </button>
          <button
            type="submit"
            className={btn.cta}
            disabled={convert.isPending}
          >
            {tr("추가하기")}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** Enter sends, Shift+Enter breaks the line; Enter while a Korean syllable is still
 * being composed only commits the syllable. */
const MENTION_AT_END = /(^|\s)@([\w가-힣-]*)$/;
/** "/na" typed as the first word, or right after the @mentions that open a message. */
const SLASH_AT_START = /^((?:@[\w가-힣-]+\s+)*)\/([\w:.-]*)$/;
const LEADING_MENTION = /^\s*@([\w가-힣-]+)\s/;

/** Syntax colouring for the composer; the textarea itself remains the editable control. */
/** Which agent answers a composer message: one it @mentions, else the thread's own;
 * in the chat view nobody else (default chat runs on the picked model: ""), except in
 * coding mode, which keeps the channel's agent because it works in the project folder.
 * Elsewhere the channel's /ask agent. */
export function chatAgentName(o: {
  mention?: string;
  sticky?: string;
  chatBar: boolean;
  coding: boolean;
  channelAgent?: string;
}): string {
  return (
    o.mention ??
    o.sticky ??
    (o.chatBar && !o.coding ? undefined : o.channelAgent) ??
    ""
  );
}

export function ComposerHighlight({
  text,
  agents,
  skills,
}: {
  text: string;
  agents: { name: string }[];
  skills: { name: string }[];
}) {
  const handles = new Map(
    agents.map((agent) => [agent.name.toLowerCase(), agent.name]),
  );
  const commands = new Set(
    [...SLASH, ...skills.map((skill) => `/${skill.name}`)].map((name) =>
      name.toLowerCase(),
    ),
  );
  const tokens: {
    start: number;
    end: number;
    kind: "agent" | "command";
    name?: string;
  }[] = [];
  const mentionPattern = /(?<![\w@])@[A-Za-z0-9_가-힣-]+/g;
  for (const match of text.matchAll(mentionPattern)) {
    const name = handles.get(match[0].slice(1).toLowerCase());
    if (name)
      tokens.push({
        start: match.index,
        end: match.index + match[0].length,
        kind: "agent",
        name,
      });
  }
  const slash = /^(\s*)(\/[\w:.-]+)/.exec(text);
  if (slash && commands.has(slash[2].toLowerCase())) {
    const start = slash[1].length;
    tokens.push({ start, end: start + slash[2].length, kind: "command" });
  }
  tokens.sort((a, b) => a.start - b.start);

  const parts = [];
  let cursor = 0;
  for (const [index, token] of tokens.entries()) {
    if (cursor < token.start) parts.push(text.slice(cursor, token.start));
    const value = text.slice(token.start, token.end);
    parts.push(
      <span
        key={`${token.start}:${index}`}
        className={token.kind === "command" ? "text-warn" : undefined}
        style={token.name ? { color: agentInfo(token.name).text } : undefined}
      >
        {value}
      </span>,
    );
    cursor = token.end;
  }
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
}

/** Message box of a channel feed, or of a thread (`root`): the same slash commands,
 * agent skills and @mentions work in both. */
export function Composer({
  channel,
  root,
  sessionId,
  narrow = false,
  agentSession = false,
  onPosted,
  placeholder,
  draft,
  chatBar = false,
  historyChars = 0,
  disabled = false,
}: {
  channel: Channel;
  /** The thread replied to: its agent gets the skills, its coding mode the toggle. */
  root?: Message;
  /** DM: continue this conversation instead of the current one. */
  sessionId?: string;
  narrow?: boolean;
  /** A new message starts a conversation with the channel's agent (chat view, v0.2). */
  agentSession?: boolean;
  onPosted?: (message: Message) => void;
  placeholder?: string;
  /** Text put into the box from outside (quick-start prompts); changes replace it. */
  draft?: { text: string; key: number };
  /** The chat view's bar: permission mode, agent picker, context ring (v0.2). */
  chatBar?: boolean;
  /** Characters of the conversation so far, for the context ring. */
  historyChars?: number;
  /** Hold sending (the thread to reply to is still loading). */
  disabled?: boolean;
}) {
  const threadRootId = root?.id;
  const post = usePostMessage();
  const agents = useAgents();
  const settings = useAgentSettings();
  const [text, setText] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!draft) return;
    setText(draft.text);
    input.current?.focus();
  }, [draft]);
  const highlight = useRef<HTMLDivElement>(null);
  const files = useAttachmentDrafts();
  const drop = useFileDrop(files.add);
  const picker = useRef<HTMLInputElement>(null);
  const dm = channel.kind === "dm";
  const dmAgent = agents.data?.find((a) => a.id === channel.default_agent_id);
  const channelDefault = agents.data?.find(
    (a) => a.id === channel.default_agent_id,
  );
  const fallback = agents.data?.find(
    (a) => a.name === settings.data?.default_agent,
  );
  const askTarget = channelDefault ?? fallback;
  // Chat view: a thread keeps its agent (default chat's runner is not in the list).
  const stickyName = agents.data?.find(
    (a) => a.id === root?.sticky_agent_id,
  )?.name;
  // An @mention of a known agent anywhere in the text calls that agent.
  const mentioned = [...text.matchAll(/(^|\s)@([\w가-힣-]+)/g)]
    .map((m) => m[2].toLowerCase())
    .find((handle) => agents.data?.some((a) => a.name === handle));
  // Coding mode (channels with a project folder): a thread keeps it until switched.
  const codeable = !dm && Boolean(channel.workspace_path);
  const [coding, setCoding] = useState(root?.coding ?? false);
  useEffect(() => setCoding(root?.coding ?? false), [root?.coding]);
  const chosenName = chatAgentName({
    mention: mentioned,
    sticky: stickyName,
    chatBar: Boolean(chatBar),
    coding,
    channelAgent: askTarget?.name,
  });
  const chosenAgent = agents.data?.find((a) => a.name === chosenName);

  // The agent a "/name" goes to, for its skills: the DM's, the one named first, the
  // thread's, or the channel's agent in coding mode.
  const stickyAgent = agents.data?.find((a) => a.id === root?.sticky_agent_id);
  const skillAgent = dm
    ? dmAgent?.name
    : (LEADING_MENTION.exec(text)?.[1] ??
      (chatBar ? chosenName || undefined : undefined) ??
      stickyAgent?.name ??
      (coding && codeable ? askTarget?.name : undefined));
  const skills = useAgentSkills(skillAgent);

  // Completion (Tab or Enter, ↑↓ to choose, Esc to close): "@cl" at the caret →
  // agents whose handle or display name starts with it; "/de" as the first word →
  // Argos commands and the agent's skills.
  const typed = MENTION_AT_END.exec(text)?.[2];
  const slash = SLASH_AT_START.exec(text);
  const lead = slash?.[1] ?? "";
  const typedSlash = slash?.[2];
  const command = dm || lead ? undefined : typedSlash;
  const skillOptions =
    typedSlash !== undefined && skillAgent
      ? (skills.data ?? [])
          .filter((s) =>
            s.name.toLowerCase().startsWith(typedSlash.toLowerCase()),
          )
          .slice(0, 50)
          .map((s) => ({
            key: `skill:${s.name}`,
            main: `/${s.name}`,
            side: s.description,
            pick: () => complete(`${lead}/${s.name} `),
          }))
      : [];
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const options: {
    key: string;
    main: string;
    side: string;
    agent?: string;
    pick: () => void;
  }[] =
    dismissed === text
      ? []
      : typedSlash !== undefined
        ? [
            ...(command === undefined
              ? []
              : COMMANDS.filter((c) =>
                  c.name.slice(1).startsWith(command.toLowerCase()),
                ).map((c) => ({
                  key: c.name,
                  main: c.name,
                  side: c.usage,
                  pick: () => complete(`${c.name} `),
                }))),
            ...skillOptions,
          ]
        : typed !== undefined
          ? (agents.data ?? [])
              .filter((a) =>
                [a.name, a.display_name].some((n) =>
                  n.toLowerCase().startsWith(typed.toLowerCase()),
                ),
              )
              .map((a) => ({
                key: a.id,
                main: a.display_name,
                side: `@${a.name}`,
                agent: a.name,
                pick: () => mention(a.name),
              }))
          : [];
  const current = Math.min(active, Math.max(0, options.length - 1));

  const send = () => {
    const body = text.trim();
    if (disabled || !canSend(text, files.drafts) || post.isPending) return;
    post.mutate(
      {
        channelId: channel.id,
        body,
        attachment_ids: files.ids,
        thread_root_id: threadRootId,
        session_id: sessionId,
        // A thread always says its mode (the toggle may switch it); a new message only
        // turns coding on.
        coding: codeable ? (threadRootId ? coding : coding || null) : null,
        agent_session: agentSession && !threadRootId,
        agent: null, // agents are called with @; otherwise default chat answers
      },
      {
        onSuccess: (message) => {
          setText("");
          files.clear();
          onPosted?.(message);
        },
      },
    );
  };

  const mention = (name: string) => {
    setText((t) =>
      t.replace(MENTION_AT_END, (_m, lead: string) => `${lead}@${name} `),
    );
    setActive(0);
    input.current?.focus();
  };

  const complete = (value: string) => {
    setText(value);
    setActive(0);
    input.current?.focus();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return; // Korean IME still composing a syllable
    if (options.length > 0) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const step = e.key === "ArrowDown" ? 1 : -1;
        setActive((current + step + options.length) % options.length);
        return;
      }
      if (
        (e.key === "Tab" && !e.shiftKey) ||
        (e.key === "Enter" && !e.shiftKey)
      ) {
        e.preventDefault();
        options[current].pick();
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setDismissed(text);
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  const insert = (command: string) => {
    setText((t) => `${command} ${t.replace(/^\/\w+\s*/, "")}`);
    input.current?.focus();
  };

  const inputId = threadRootId ? "thread-reply" : "composer";
  return (
    <div
      className={`relative ${narrow ? "px-5 pb-[18px]" : `${FEED_COLUMN} px-8 max-md:px-4 pb-6`}`}
    >
      {options.length > 0 && (
        <div
          role="listbox"
          aria-label={
            typedSlash !== undefined ? tr("명령 고르기") : tr("에이전트 부르기")
          }
          className={`absolute bottom-full ${narrow ? "left-5" : "left-8"} mb-2 flex max-h-80 max-w-[560px] min-w-[260px] flex-col gap-0.5 overflow-y-auto p-1.5 ${popover}`}
        >
          {options.map((o, i) => (
            <button
              key={o.key}
              type="button"
              role="option"
              aria-selected={i === current}
              ref={
                i === current
                  ? (el) => el?.scrollIntoView({ block: "nearest" })
                  : undefined
              }
              onMouseEnter={() => setActive(i)}
              onClick={o.pick}
              className="flex h-9 cursor-pointer items-center gap-2 rounded-xl px-2.5 text-left text-[13.5px] aria-selected:bg-inset"
            >
              {o.agent && <AgentAvatar id={o.agent} size={20} />}
              <span
                className={`shrink-0 text-ink ${o.agent ? "grow" : "font-mono"}`}
              >
                {o.main}
              </span>
              <span
                className={`font-mono text-[11.5px] text-meta ${o.agent ? "" : "grow truncate"}`}
              >
                {o.side}
              </span>
            </button>
          ))}
          <span className="px-2.5 pt-1 pb-0.5 text-[11px] text-meta">
            {tr("Tab·Enter 선택 · ↑↓ 이동 · Esc 닫기")}
          </span>
        </div>
      )}
      <div
        {...drop.handlers}
        className={`${card} relative flex flex-col gap-3 px-[18px] pt-4 pb-3 ${drop.over ? "border-ink" : ""}`}
      >
        {drop.over && (
          <span className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-3xl bg-card/90 text-[13px] font-medium text-ink">
            {tr("여기에 놓아 첨부")}
          </span>
        )}
        <DraftChips
          drafts={files.drafts}
          onRemove={files.remove}
          onRetry={files.retry}
        />
        <label htmlFor={inputId} className="sr-only">
          {threadRootId ? tr("스레드에 답장") : tr("메시지 입력")}
        </label>
        <div className="relative">
          <div
            ref={highlight}
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 overflow-hidden whitespace-pre-wrap break-words p-0 font-sans text-[15px] leading-[1.6] text-text"
          >
            <ComposerHighlight
              text={text}
              agents={agents.data ?? []}
              skills={skills.data ?? []}
            />
            {text.endsWith("\n") && " "}
          </div>
          <textarea
            id={inputId}
            ref={input}
            rows={Math.min(6, Math.max(1, text.split("\n").length))}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKeyDown}
            onScroll={(e) => {
              if (highlight.current)
                highlight.current.scrollTop = e.currentTarget.scrollTop;
            }}
            onPaste={(e) => {
              const pasted = pastedFiles(e.clipboardData);
              if (pasted.length === 0) return;
              e.preventDefault();
              files.add(pasted);
            }}
            placeholder={
              placeholder ??
              (chatBar && chosenAgent
                ? threadRootId
                  ? tt`${chosenAgent.display_name}에게 답장…`
                  : tt`${chosenAgent.display_name}에게 메시지 — 새 대화가 시작돼요`
                : null) ??
              (chatBar && !(coding && codeable)
                ? threadRootId
                  ? tr(
                      "답장… (@이름으로 봇 호출)",
                      "Reply… (@name calls a bot)",
                    )
                  : tr(
                      "메시지 — 새 대화가 시작돼요 (@이름으로 봇 호출)",
                      "Message — starts a new conversation (@name calls a bot)",
                    )
                : null) ??
              (coding && codeable
                ? tr("코딩 모드 — 작업 폴더에서 파일·셸을 다뤄요 (/로 스킬)")
                : threadRootId
                  ? tr("스레드에 답장… (/task, /debate 같은 명령도 돼요)")
                  : dm
                    ? tt`${dmAgent?.display_name ?? tr("에이전트")}에게 메시지`
                    : tt`${channel.name === "inbox" ? tr("내 공간") : `#${channel.name}`}에 적기 — 그냥 쓰면 Argos가 알아서 정리해요`)
            }
            className="relative z-10 block w-full resize-none border-0 bg-transparent p-0 font-sans text-[15px] leading-[1.6] break-words text-transparent caret-text selection:bg-step-3/30 outline-none placeholder:text-meta focus-visible:outline-none"
          />
        </div>
        {chatBar ? (
          <div className="flex items-center gap-1.5 max-md:gap-1">
            <button
              type="button"
              aria-label={tr("파일 붙이기")}
              title={tr("파일 붙이기")}
              onClick={() => picker.current?.click()}
              className="flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-full bg-inset text-text-2 hover:text-ink"
            >
              <PaperclipIcon size={15} />
            </button>
            <input
              ref={picker}
              type="file"
              multiple
              hidden
              onChange={(e) => {
                files.add(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
            <PermissionSelect channel={channel} />
            {codeable && (
              <button
                type="button"
                aria-pressed={coding}
                title={channel.workspace_path ?? undefined}
                onClick={() => setCoding((c) => !c)}
                className="h-8 shrink-0 cursor-pointer rounded-full bg-inset px-3 text-[12px] font-medium text-text-2 hover:text-ink aria-pressed:bg-step-5 aria-pressed:text-on-dark"
              >
                {tr("코딩")}
              </button>
            )}
            <span className="min-w-0 grow" />
            {post.error && (
              <span
                role="alert"
                className="truncate text-[12px] text-danger max-md:hidden"
              >
                {post.error.message}
              </span>
            )}
            {chosenAgent ? <AgentBadge agent={chosenAgent} /> : <ModelPicker />}
            <ContextRing
              chars={historyChars + text.length}
              backend={chosenAgent?.backend ?? "native"}
            />
            <button
              type="button"
              aria-label={tr("보내기")}
              onClick={send}
              disabled={
                disabled || !canSend(text, files.drafts) || post.isPending
              }
              className="flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-full bg-cta text-on-cta shadow-raised disabled:opacity-40"
            >
              <ArrowUpIcon size={15} />
            </button>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-1.5 max-md:flex-nowrap">
            {/* Phones: the chips scroll sideways in one row, the send button stays put. */}
            <div className="flex min-w-0 grow flex-nowrap items-center gap-1.5 overflow-x-auto *:shrink-0 md:contents">
              <button
                type="button"
                aria-label={tr("파일 붙이기")}
                title={tr("파일 붙이기")}
                onClick={() => picker.current?.click()}
                className="flex size-7 cursor-pointer items-center justify-center rounded-full bg-inset text-text-2 hover:text-ink"
              >
                <PaperclipIcon size={14} />
              </button>
              <input
                ref={picker}
                type="file"
                multiple
                hidden
                onChange={(e) => {
                  files.add(Array.from(e.target.files ?? []));
                  e.target.value = ""; // the same file can be picked again
                }}
              />
              {!dm &&
                SLASH.map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => insert(c)}
                    className="h-7 cursor-pointer rounded-full bg-inset px-[11px] font-mono text-[11.5px] text-text-2 hover:text-ink"
                  >
                    {c}
                  </button>
                ))}
              {codeable && (
                <button
                  type="button"
                  aria-pressed={coding}
                  title={channel.workspace_path ?? undefined}
                  onClick={() => setCoding((c) => !c)}
                  className="h-7 cursor-pointer rounded-full bg-inset px-[11px] text-[11.5px] font-medium text-text-2 hover:text-ink aria-pressed:bg-step-5 aria-pressed:text-on-dark"
                >
                  {tr("코딩")}
                </button>
              )}
            </div>
            <span className="grow max-md:hidden" />
            {post.error ? (
              <span role="alert" className="text-[12px] text-danger">
                {post.error.message}
              </span>
            ) : narrow ? null : (
              <span className="text-[12px] text-meta max-md:hidden">
                {dm ? (
                  <>
                    {tr("받는 이 ·") + " "}
                    <AgentName id={dmAgent?.name} />
                  </>
                ) : (
                  <>
                    {tr("@로 봇 호출 · /ask는") + " "}
                    <AgentName id={askTarget?.name} />
                    {channelDefault ? tr(" (채널 기본)") : tr(" (기본)")}
                  </>
                )}
              </span>
            )}
            <button
              type="button"
              aria-label={tr("보내기")}
              onClick={send}
              disabled={
                disabled || !canSend(text, files.drafts) || post.isPending
              }
              className="flex size-9 cursor-pointer items-center justify-center rounded-full bg-cta text-on-cta shadow-raised disabled:opacity-40"
            >
              <ArrowUpIcon size={15} />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

function AgentName({ id }: { id: string | undefined }) {
  if (!id) return <span>{tr("없음")}</span>;
  const agent = agentInfo(id);
  return (
    <span className="font-medium" style={{ color: agent.text }}>
      {agent.name}
    </span>
  );
}

/** Right panel for ?thread=<id>. */
export function ThreadReplies({
  root,
  replies,
  channelId,
  wide = false,
  scrollerRef,
  chatBar = false,
}: {
  root: Message;
  replies: Message[];
  channelId: string;
  wide?: boolean;
  /** The scrolling list, for a caller that follows new replies (chat view). */
  scrollerRef?: Ref<HTMLDivElement>;
  /** The chat view: its composer bar (agent picker, permissions, context ring). */
  chatBar?: boolean;
}) {
  const channels = useChannels();
  const channel = channels.data?.channels.find((c) => c.id === channelId);
  if (!channel) return null;
  const column = wide ? FEED_COLUMN : "";

  return (
    <>
      <div
        ref={scrollerRef}
        className="flex min-h-0 grow flex-col overflow-y-auto"
      >
        <div
          className={`flex flex-col gap-5 pb-4 ${wide ? "px-8" : "px-5"} ${column}`}
        >
          <MessageItem message={root} channel={channel} inlineReplies={false} />
          <div className="h-px bg-line-soft" />
          {replies.length === 0 && (
            <p className="m-0 text-[13px] text-meta">
              {tr("아직 답글이 없어요.")}
            </p>
          )}
          {replies.map((m) => (
            <MessageItem key={m.id} message={m} channel={channel} />
          ))}
        </div>
      </div>
      <div className={column}>
        <Composer
          channel={channel}
          root={root}
          narrow={!wide}
          chatBar={chatBar}
          historyChars={[root, ...replies].reduce(
            (n, m) => n + m.body.length,
            0,
          )}
        />
      </div>
    </>
  );
}
