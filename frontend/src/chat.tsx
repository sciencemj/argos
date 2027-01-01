import { useQueryClient } from "@tanstack/react-query";
import {
  type FormEvent,
  type KeyboardEvent,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useStreamText } from "./agentStream";
import {
  ACTIVE,
  type Approval,
  type ChatMessage,
  type Effort,
  imageUrl,
  isUnsent,
  type PermissionMode,
  type Pin,
  type Run,
  type RunStep,
  type Space,
  threadRunsQuery,
  threadsQuery,
  useApprovals,
  useBots,
  useCancelRun,
  useChooseForRepeating,
  useFullAuto,
  useMessageLink,
  useMessages,
  usePickOption,
  useProviders,
  useResolveApproval,
  useRouterConfig,
  useSendMessage,
  useThreadRuns,
  useThreads,
  useUpdateSpace,
  useUploadFiles,
  useUploadImage,
} from "./api";
import { type ArtifactKind, ArtifactView } from "./artifact";
import {
  BrowserMini,
  pastLaptop,
  useBrowserMini,
  useLaptopRoom,
} from "./browserPanel";
import { ContextRing } from "./contextRing";
import {
  conversation,
  openedAt,
  setConversation,
  useConversation,
} from "./conversation";
import { OpenDraftButton, paragraphs } from "./DraftPanel";
import { inDesktopApp, openExternal } from "./desktop";
import { FULL_AUTO_SETTING, lockFullAuto } from "./fullAuto";
import { t } from "./i18n";
import {
  ArrowUpIcon,
  CloseIcon,
  ForwardIcon,
  ImageIcon,
  LockIcon,
  MicIcon,
  PaperclipIcon,
  PencilIcon,
  PlusIcon,
  ShieldAskIcon,
  StopIcon,
} from "./icons";
import { Markdown } from "./markdown";
import { EFFORT_LABEL, ModelPicker, useChatModel } from "./modelPicker";
import { useFollowEnd, usePassed, useSmoothText } from "./motion";
import { RunStatus } from "./runStatus";
import {
  AnswerContext,
  type Answering,
  type Ask,
  DecisionTray,
  useAnswerInComposer,
} from "./tray";
import {
  BotDot,
  botColor,
  btn,
  Chip,
  column,
  ErrorText,
  Floating,
  field,
  formatTime,
  localityLabel,
  type Option,
  reach,
  SelectMenu,
  Skeleton,
} from "./ui";
import { useVoice } from "./voice";
import { subject } from "./when";

export const TOOL_LABEL: Record<string, string> = {
  list_spaces: t("스페이스 보기", "List spaces"),
  list_tasks: t("할 일 보기", "List tasks"),
  create_task: t("할 일 추가", "Add task"),
  update_task: t("할 일 고치기", "Edit task"),
  delete_task: t("할 일 지우기", "Delete task"),
  list_events: t("일정 보기", "List events"),
  create_event: t("일정 추가", "Add event"),
  update_event: t("일정 고치기", "Edit event"),
  delete_event: t("일정 지우기", "Delete event"),
  remember: t("기억하기", "Save memory"),
  recall: t("기억 찾기", "Search memories"),
  search_knowledge: t("자료 찾기", "Search files"),
  render_artifact: t("아티팩트 그리기", "Create artifact"),
  os_context: t("최근 맥락 보기", "Read recent context"),
  create_draft: t("초안 만들기", "Create draft"),
  propose_draft_edit: t("초안 수정 제안", "Suggest draft edit"),
  browser_open: t("웹 열기", "Open web page"),
  browser_read: t("웹 읽기", "Read web page"),
  browser_find: t("웹에서 찾기", "Find on web page"),
  browser_back: t("웹 뒤로 가기", "Go back a page"),
  browser_screenshot: t("웹 화면 보기", "Look at web page"),
  browser_click: t("웹에서 누르기", "Click on web page"),
  browser_type: t("웹에 입력", "Type on web page"),
};

const toolLabel = (name?: string | null) =>
  name ? (TOOL_LABEL[name] ?? name) : t("도구", "Tool");

const MODES: Option<PermissionMode>[] = [
  {
    value: "ask",
    label: t("매번 묻기", "Ask every time"),
    hint: t(
      "추가하고 고치고 지우기 전에 늘 물어요",
      "Always asks before adding, editing or deleting",
    ),
    icon: <ShieldAskIcon />,
  },
  {
    value: "auto_edit",
    label: t("자동 편집", "Auto edit"),
    hint: t(
      "추가하고 고치는 일은 바로 하고, 지우기 전에는 물어요",
      "Adds and edits right away, asks before deleting",
    ),
    icon: <PencilIcon size={16} />,
  },
  {
    value: "full_auto",
    label: t("전부 자동", "Full auto"),
    hint: t(
      "지우는 일까지 묻지 않고 해요. 자동화가 지우거나 웹사이트에서 보내고 지울 때는 물어요",
      "Never asks, even before deleting. Still asks when an automation deletes, or to send or delete on websites",
    ),
    icon: (
      <span className="text-warn">
        <ForwardIcon />
      </span>
    ),
  },
];

const ADAPTER_LABEL: Record<string, string> = {
  tev: "Tev1",
  custom_model: t("라우터", "Router"),
  rule: t("규칙", "Rules"),
  pinned: t("직접 선택", "Picked by you"),
};

type Decision = {
  adapter?: string;
  tier?: string;
  private?: boolean;
  source?: string;
  locality?: string;
  provider_name?: string;
  model_id?: string;
  reason?: string;
  downgraded?: boolean;
  effort?: Effort | null;
  /** A step the model turned out not to take: it answered without. */
  effort_refused?: Effort | null;
};

/** Where the turn ran, in quiet words ("이 기기에서 답함", "클라우드 · 대체"); who routed
 * it, the provider, model and reason are in the tooltip. */
export function RouterBadge({ run }: { run: Run }) {
  const d = (run.router_decision_json ?? {}) as Decision;
  const who =
    ADAPTER_LABEL[d.adapter ?? ""] ?? d.adapter ?? t("라우터", "Router");
  const title = [
    `${who}${d.source === "fallback" ? t(" (대체)", " (fallback)") : ""}`,
    d.provider_name,
    d.model_id,
    d.reason,
    d.effort_refused &&
      t(
        `이 모델은 "${EFFORT_LABEL[d.effort_refused]}"를 지원하지 않아 단계 없이 답했어요`,
        `This model doesn't support "${EFFORT_LABEL[d.effort_refused]}", so it answered without a thinking level`,
      ),
  ]
    .filter(Boolean)
    .join(" · ");
  const place = localityLabel(d.locality ?? "") || t("모델", "Model");
  const notes = [
    d.source === "fallback" && t("대체", "Fallback"),
    d.downgraded && t("예산 한도로 로컬", "Local (budget limit)"),
    d.effort && EFFORT_LABEL[d.effort],
    d.effort_refused &&
      t("생각 단계를 지원하지 않는 모델", "No thinking levels"),
  ].filter(Boolean);
  return (
    <span
      title={title}
      className={`text-[12px] font-normal whitespace-nowrap ${
        d.locality === "cloud" ? "text-warn" : "text-meta"
      }`}
    >
      {[
        run.status === "done"
          ? t(`${place}에서 답함`, `Answered · ${place}`)
          : place,
        ...notes,
      ].join(" · ")}
    </span>
  );
}

/** Who wrote the reply (its bot in the bot's color, or Argos) and where it ran. */
function Byline({ run }: { run: Run }) {
  const { data: bots = [] } = useBots();
  const bot = bots.find((b) => b.id === run.bot_id);
  return (
    <p className="m-0 flex flex-wrap items-center gap-x-2 text-[13.5px] font-medium text-ink">
      <BotDot
        color={botColor(bots, run.bot_id)}
        busy={ACTIVE.has(run.status)}
      />
      {bot?.display_name ?? "Argos"}
      <RouterBadge run={run} />
    </p>
  );
}

/** Tool arguments as short "key value" pairs instead of raw JSON. */
function Args({ args }: { args: unknown }) {
  if (args === null || args === undefined) return null;
  const entries =
    typeof args === "object" && !Array.isArray(args)
      ? Object.entries(args as Record<string, unknown>)
      : [["", args] as const];
  const show = (value: unknown) => {
    const text = typeof value === "string" ? value : JSON.stringify(value);
    return text.length > 80 ? `${text.slice(0, 80)}…` : text;
  };
  return (
    <span className="flex min-w-0 flex-1 flex-wrap gap-x-3 gap-y-0.5 text-[12px]">
      {entries.map(([key, value]) => (
        <span key={key} className="min-w-0 break-all">
          {key && (
            <span className="mr-1 font-mono text-[12px] text-meta">{key}</span>
          )}
          <span className="text-text-2">{show(value)}</span>
        </span>
      ))}
    </span>
  );
}

/** What the turn did, in words: "한 일: 할 일 추가, 일정 보기 외 1개". */
function stepSummary(calls: RunStep[]): string {
  const names = [...new Set(calls.map((s) => toolLabel(s.tool_name)))];
  const more = names.length - 2;
  const first = names.slice(0, 2).join(", ");
  return t(
    `한 일: ${first}${more > 0 ? ` 외 ${more}개` : ""}`,
    `Steps: ${first}${more > 0 ? ` and ${more} more` : ""}`,
  );
}

type ArtifactArgs = {
  title?: unknown;
  kind?: unknown;
  code?: unknown;
  state?: unknown;
};
const KINDS = new Set(["html", "svg", "mermaid", "tsx"]);

function Steps({
  steps,
  spaceId,
}: {
  steps: RunStep[];
  spaceId?: string | null;
}) {
  const calls = steps.filter((s) => s.kind === "tool_call");
  if (calls.length === 0) return null;
  const results = steps.filter((s) => s.kind === "tool_result");
  // Artifacts the tool accepted draw inline, outside the collapsed step list.
  const artifacts = calls.filter((step, index) => {
    const args = (step.args_json ?? {}) as ArtifactArgs;
    const result = results[index]?.result_json as
      | { rendered?: boolean }
      | undefined;
    return (
      step.tool_name === "render_artifact" &&
      result?.rendered === true &&
      typeof args.code === "string" &&
      KINDS.has(String(args.kind))
    );
  });
  // Drafts the agent saved with create_draft open beside the chat.
  const drafts = calls.flatMap((step, index) => {
    const result = results[index]?.result_json as
      | { id?: string; title?: string }
      | undefined;
    return step.tool_name === "create_draft" && result?.id
      ? [{ id: result.id, title: result.title ?? t("초안", "Draft") }]
      : [];
  });
  const failed = results.filter(
    (r) => (r.result_json as { error?: string } | null)?.error,
  ).length;
  return (
    <>
      {spaceId &&
        artifacts.map((step) => {
          const args = step.args_json as ArtifactArgs;
          const title = String(args.title ?? t("아티팩트", "Artifact"));
          return (
            <div key={step.id} className="flex flex-col gap-1">
              <ArtifactView
                stepId={step.id}
                spaceId={spaceId}
                title={title}
                kind={args.kind as ArtifactKind}
                code={args.code as string}
                initialState={args.state}
              />
              <OpenDraftButton
                spaceId={spaceId}
                title={title}
                sourceStepId={step.id}
              />
            </div>
          );
        })}
      {spaceId &&
        drafts.map((draft) => (
          <div
            key={draft.id}
            className="flex items-center gap-2 rounded-2xl border border-line-soft bg-card px-3 py-2 text-[13.5px]"
          >
            <Chip>{t("초안", "Draft")}</Chip>
            <span className="min-w-0 flex-1 truncate text-text">
              {draft.title}
            </span>
            <OpenDraftButton
              spaceId={spaceId}
              title={draft.title}
              draftId={draft.id}
            />
          </div>
        ))}
      <details className="text-[12px] text-text-2">
        <summary className="cursor-pointer text-meta transition-colors hover:text-ink">
          {stepSummary(calls)}
          {failed > 0 && (
            <span className="text-danger">
              {t(` · 실패 ${failed}`, ` · ${failed} failed`)}
            </span>
          )}
        </summary>
        <ol className="m-0 mt-2 flex list-none flex-col gap-1.5 p-0">
          {calls.map((step, index) => {
            const result = results[index]?.result_json as
              | { error?: string; deleted?: string; title?: string }
              | undefined;
            return (
              <li key={step.id} className="flex flex-wrap items-baseline gap-2">
                <Chip>{toolLabel(step.tool_name)}</Chip>
                <Args
                  // What was deleted is not there any more: its name, not its id.
                  args={
                    result?.deleted && result.title
                      ? { title: result.title }
                      : step.args_json
                  }
                />
                <span className={result?.error ? "text-danger" : "text-meta"}>
                  {result === undefined
                    ? t("실행 중…", "Running…")
                    : result.error
                      ? t("실패", "Failed")
                      : t("완료", "Done")}
                </span>
              </li>
            );
          })}
        </ol>
      </details>
    </>
  );
}

type DecisionPayload = {
  question?: string;
  context?: string;
  options?: string[];
  recommended?: number | null;
  task_id?: string | null;
  space_id?: string;
  actor?: string;
};

/** "튜터가": the agent that asks, in its own color. */
function Asker({ actor }: { actor?: string }) {
  const { data: bots = [] } = useBots();
  const name = actor?.replace(/^agent:/, "") ?? "argos";
  const bot = bots.find((b) => b.name === name);
  const shown =
    bot?.display_name ?? (name.toLowerCase() === "argos" ? "Argos" : name);
  return (
    <span className="font-medium" style={{ color: botColor(bots, bot?.id) }}>
      {subject(shown)}
    </span>
  );
}

/** An agent's question with its evidence and 2-5 choices (action "decision"). Picking
 * one posts it into the space it was asked in, where the agent carries on. */
function DecisionCard({ approval }: { approval: Approval }) {
  const resolve = useResolveApproval();
  const pickOption = usePickOption();
  const answerInComposer = useAnswerInComposer();
  const [note, setNote] = useState("");
  const payload = approval.payload_json as DecisionPayload;
  const busy = resolve.isPending;
  // One answer per card even on a fast double click (before `busy` re-renders);
  // the server refuses a second one anyway (409).
  const sent = useRef(false);
  const answer = (body: {
    approve: boolean;
    choice?: string;
    note?: string;
  }) => {
    if (sent.current) return Promise.resolve();
    sent.current = true;
    return resolve.mutateAsync({ id: approval.id, ...body }).then(
      () => undefined,
      (error: Error) => {
        sent.current = false;
        throw error;
      },
    );
  };
  // Buttons show the error on the card (resolve.error).
  const tell = (body: Parameters<typeof answer>[0]) =>
    void answer(body).catch(() => {});
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (note.trim()) tell({ approve: true, note: note.trim() });
  };
  return (
    <section
      aria-label={t(
        `결정 요청: ${payload.question ?? ""}`,
        `Decision needed: ${payload.question ?? ""}`,
      )}
      className="flex flex-col gap-1.5"
    >
      <div className="flex min-h-5 flex-wrap items-center gap-x-2 pr-36 text-[12px] text-meta">
        <span>
          {t(
            <>
              <Asker actor={payload.actor} /> 물어봐요
            </>,
            <>
              <Asker actor={payload.actor} /> asks
            </>,
          )}
        </span>
        {approval.task_title && payload.space_id && (
          <Link
            to={`/s/${payload.space_id}?tab=tasks`}
            className="min-w-0 truncate text-text-3 hover:text-ink"
          >
            {t("할 일", "Task")} · {approval.task_title}
          </Link>
        )}
      </div>
      <p className="m-0 text-[15px] font-medium break-keep text-ink">
        {payload.question}
      </p>
      {payload.context && (
        <p className="m-0 text-[13.5px] whitespace-pre-wrap text-text-2 select-text">
          {payload.context}
        </p>
      )}
      <div className="mt-1.5 flex flex-wrap gap-2">
        {(payload.options ?? []).map((option, i) => {
          const recommended = i === payload.recommended;
          return (
            <button
              key={option}
              type="button"
              className={recommended ? `${btn.cta} tray-choice` : btn.outline}
              disabled={busy}
              onClick={() => pickOption(approval.id, option)}
            >
              {option}
              {recommended && (
                <span className="text-[12px] font-normal opacity-80">
                  {t("추천", "Recommended")}
                </span>
              )}
            </button>
          );
        })}
        {answerInComposer && (
          <>
            <button
              type="button"
              className={btn.ghost}
              disabled={busy}
              onClick={() =>
                answerInComposer({
                  id: approval.id,
                  to: payload.question ?? t("질문", "the question"),
                  send: (text) => answer({ approve: true, note: text }),
                })
              }
            >
              {t("직접 답하기", "Write an answer")}
            </button>
            <button
              type="button"
              className={btn.ghost}
              disabled={busy}
              onClick={() => tell({ approve: false })}
            >
              {t("정하지 않음", "Leave undecided")}
            </button>
          </>
        )}
      </div>
      {!answerInComposer && (
        <form onSubmit={submit} className="mt-1.5 flex items-center gap-2">
          <input
            aria-label={t("직접 답하기", "Write an answer")}
            placeholder={t("직접 답하기", "Your answer")}
            className={field}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <button
            type="submit"
            className={btn.outline}
            disabled={busy || !note.trim()}
          >
            {t("보내기", "Send")}
          </button>
          <button
            type="button"
            className={btn.ghost}
            disabled={busy}
            onClick={() => tell({ approve: false })}
          >
            {t("정하지 않음", "Leave undecided")}
          </button>
        </form>
      )}
      <ErrorText error={resolve.error} />
    </section>
  );
}

export function ApprovalCard({ approval }: { approval: Approval }) {
  if (approval.action === "decision")
    return <DecisionCard approval={approval} />;
  return <ToolApprovalCard approval={approval} />;
}

function ToolApprovalCard({ approval }: { approval: Approval }) {
  const resolve = useResolveApproval();
  const payload = approval.payload_json as {
    tool?: string;
    kind?: string;
    args?: unknown;
    title?: string; // MCP requests name the item
    actor?: string;
  };
  const destructive = payload.kind === "destructive";
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex min-h-5 flex-wrap items-center gap-x-2 pr-36 text-[12px] text-meta">
        <span className="font-medium text-danger">
          {t("승인 대기", "Needs approval")}
        </span>
        {payload.actor && (
          <span>
            {t(
              <>
                <Asker actor={payload.actor} /> 요청했어요
              </>,
              <>
                Requested by <Asker actor={payload.actor} />
              </>,
            )}
          </span>
        )}
      </div>
      <p className="m-0 text-[15px] font-medium text-ink">
        {toolLabel(payload.tool)}
      </p>
      {payload.title ? (
        <p className="m-0 text-[13.5px] text-text">{payload.title}</p>
      ) : (
        <Args args={payload.args} />
      )}
      <ErrorText error={resolve.error} />
      <div className="mt-1.5 flex gap-2">
        <button
          type="button"
          className={destructive ? btn.danger : btn.outline}
          disabled={resolve.isPending}
          onClick={() => resolve.mutate({ id: approval.id, approve: true })}
        >
          {t("승인", "Approve")}
        </button>
        <button
          type="button"
          className={btn.ghost}
          disabled={resolve.isPending}
          onClick={() => resolve.mutate({ id: approval.id, approve: false })}
        >
          {t("거절", "Decline")}
        </button>
      </div>
    </div>
  );
}

/** An answer that went round in circles waits here for what the user wants. */
function RepeatingCard({ run }: { run: Run }) {
  const choose = useChooseForRepeating();
  const button = (
    choice: "anew" | "on" | "end",
    name: string,
    className: string,
  ) => (
    <button
      type="button"
      className={className}
      disabled={choose.isPending}
      onClick={() => choose.mutate({ id: run.id, choice })}
    >
      {name}
    </button>
  );
  return (
    <section
      aria-label={t(
        "답이 같은 말을 반복할 때",
        "When an answer repeats itself",
      )}
      className="rise-in flex flex-col gap-1.5 rounded-2xl border border-line-soft bg-card p-4"
    >
      <p className="m-0 text-[15px] font-medium break-keep text-ink">
        {t(
          "답이 같은 말을 반복하는 것 같아요. 어떻게 할까요?",
          "The answer seems to be repeating itself. What should Argos do?",
        )}
      </p>
      <p className="m-0 text-[13.5px] break-keep text-text-2">
        {t(
          "다시 쓰면 반복하기 전부터 다르게 써요. 몇 분 안에 고르지 않으면 반복하기 전까지만 남기고 끝내요.",
          "Rewriting continues differently from before the repetition. If you don't choose within a few minutes, the answer ends there and keeps only what came before.",
        )}
      </p>
      <div className="mt-1.5 flex flex-wrap gap-2">
        {button("anew", t("다시 쓰기", "Rewrite"), btn.cta)}
        {button("on", t("계속하기", "Keep going"), btn.outline)}
        {button("end", t("끝내기", "End here"), btn.outline)}
      </div>
      <ErrorText error={choose.error} />
    </section>
  );
}

function PendingReply({ run, approvals }: { run: Run; approvals: Approval[] }) {
  const text = useSmoothText(useStreamText(run.id));
  const waiting = approvals.filter((a) => a.run_id === run.id);
  return (
    <div className="rise-in flex flex-col gap-2">
      <Byline run={run} />
      {text && <Markdown text={text} />}
      <Steps steps={run.steps ?? []} spaceId={run.space_id} />
      <RunStatus run={run} toolLabel={toolLabel} />
      {run.status === "repeating" && <RepeatingCard run={run} />}
      {waiting.map((a) => (
        <div
          key={a.id}
          className="rise-in rounded-2xl border border-line-soft bg-card p-4"
        >
          <ApprovalCard approval={a} />
        </div>
      ))}
    </div>
  );
}

type Escalate = { label: string; onClick: () => void; pending: boolean };

/** "더 강한 모델로 다시 답하기": asks the same question again on the strong tier. */
function EscalateButton({ escalate }: { escalate?: Escalate }) {
  if (!escalate) return null;
  return (
    <button
      type="button"
      className={`${btn.ghost} h-8 self-start px-2 text-[12px]`}
      title={t(
        `${escalate.label}로 다시 답해요`,
        `Answers again with ${escalate.label}`,
      )}
      disabled={escalate.pending}
      onClick={escalate.onClick}
    >
      {t("더 강한 모델로 다시 답하기", "Try a stronger model")}
    </button>
  );
}

/** A reply's first line, without Markdown marks, as its draft's title. */
const draftTitle = (body: string) =>
  (body.trim().split("\n")[0] ?? "")
    .replace(/^[#>*\-\s]+|[*_`]/g, "")
    .slice(0, 80) || t("초안", "Draft");

function Reply({
  message,
  run,
  escalate,
}: {
  message: ChatMessage;
  run?: Run;
  escalate?: Escalate;
}) {
  return (
    <div className="flex flex-col gap-2">
      {run && <Byline run={run} />}
      <Markdown text={message.body} />
      {run && <Ended run={run} written />}
      {run && <Steps steps={run.steps ?? []} spaceId={run.space_id} />}
      <div className="flex flex-wrap items-start gap-1">
        {/* Only replies long enough to be a document, not every short answer. */}
        {paragraphs(message.body).length >= 2 && (
          <OpenDraftButton
            spaceId={message.space_id}
            title={draftTitle(message.body)}
            sourceMessageId={message.id}
          />
        )}
        <EscalateButton escalate={escalate} />
      </div>
    </div>
  );
}

// By what the stored error starts with.
const FAILURES: Record<string, string> = {
  tool_call_cut: t(
    "모델이 도구 호출을 끝까지 쓰지 못해 아무것도 실행하지 않았어요. 다시 보내거나 다른 모델을 골라 주세요.",
    "The model didn't finish writing its tool call, so nothing was run. Send your message again or pick another model.",
  ),
  answer_repeated: t(
    "같은 말이 반복되어 멈췄어요.",
    "Stopped because the answer kept repeating itself.",
  ),
  no_room_to_answer: t(
    "생각하는 데 길이를 다 써서 답을 쓰지 못했어요. 생각 단계를 낮추거나 질문을 나눠서 보내 주세요.",
    "Thinking used up the whole length, so there was no room for an answer. Lower the thinking level or split your question.",
  ),
  context_too_small: t(
    "이 모델이 한 번에 읽을 수 있는 길이보다 대화가 길어요. 메시지를 줄이거나 컨텍스트가 더 큰 모델을 골라 주세요.",
    "This conversation is longer than the model can read at once. Shorten your message or pick a model with a larger context.",
  ),
  became_private: t(
    "답하는 동안 이 대화에 비공개 내용이 생겨 클라우드 모델로 더 보내지 않고 멈췄어요. 다시 보내면 로컬 모델이 답해요.",
    "Private content came into this conversation during the answer, so Argos stopped sending it to the cloud model. Send your message again and a local model will answer.",
  ),
};

/** How a run ended, if not with its whole answer. `written`: part of it is shown above. */
function Ended({ run, written }: { run: Run; written?: boolean }) {
  if (run.status === "cancelled")
    return (
      <p className="m-0 text-[13.5px] text-meta">
        {written ? t("중지함", "Stopped") : t("중지했어요.", "Stopped.")}
      </p>
    );
  if (run.status !== "error") return null;
  return (
    <p className="m-0 text-[13.5px] text-danger">
      {FAILURES[run.error_text?.split(":")[0] ?? ""] ??
        (written
          ? t(
              "답이 여기서 끊겼어요. 모델 연결을 확인해 주세요.",
              "The answer was cut off here. Check the model connection.",
            )
          : t(
              "답을 만들지 못했어요. 모델 연결을 확인해 주세요.",
              "Couldn't write an answer. Check the model connection.",
            ))}
    </p>
  );
}

function Failed({ run, escalate }: { run: Run; escalate?: Escalate }) {
  return (
    <div className="flex flex-col gap-2">
      <Byline run={run} />
      <Ended run={run} />
      <Steps steps={run.steps ?? []} spaceId={run.space_id} />
      <EscalateButton escalate={escalate} />
    </div>
  );
}

const AUTO = "auto";
const MAX_PICTURES = 4;

/** The chat composer: a growing textarea and one row (what to add and what the agent may do
 * by itself on the left; the model, how full its reading is, voice and send, or stop while a
 * reply is being written, on the right). Files attached or dropped go to the space's 자료 (knowledge), where the agent
 * can search them. */
function Composer({
  space,
  active,
  runs,
  placeholder,
  send,
  answering,
  onAnswering,
  onHolding,
  textareaRef,
}: {
  space: Space;
  active?: Run;
  /** The conversation's, newest first. */
  runs: Run[];
  placeholder: string;
  send: (message: {
    body: string;
    botId?: string;
    effort?: Effort;
    images?: string[];
    pin?: Pin;
  }) => Promise<unknown>;
  answering: Answering | null;
  onAnswering: (answering: Answering | null) => void;
  /** Whether it holds something unsent: text, a picture, a file or voice on its way. */
  onHolding: (holding: boolean) => void;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
}) {
  const cancel = useCancelRun();
  const updateSpace = useUpdateSpace();
  const upload = useUploadFiles(space.id);
  const { data: bots = [] } = useBots();
  const { data: providers = [] } = useProviders();
  const [params] = useSearchParams();
  // ?bot=<id> (the command bar, a bot in the sidebar) picks that bot.
  const botParam = params.get("bot");
  const [botId, setBotId] = useState(botParam ?? AUTO);
  useEffect(() => {
    if (botParam) setBotId(botParam);
  }, [botParam]);
  const [effort, setEffort] = useState<Effort | "">("");
  // The model picked here, else a bot's own: what that model takes. Otherwise the router
  // picks the model, so everything an enabled connection takes, applied only where it is
  // taken.
  const picked = bots.find((b) => b.id === botId);
  const model = useChatModel(space, providers);
  const answers = model.pin
    ? (model.model ?? model.provider)
    : picked?.provider_id
      ? picked
      : undefined;
  const pinned = answers && (answers.efforts ?? []);
  const taken = new Set(
    pinned ??
      providers
        .filter((p) => p.enabled && !(space.private && p.locality === "cloud"))
        .flatMap((p) => p.efforts ?? []),
  );
  const efforts = (Object.keys(EFFORT_LABEL) as Effort[]).filter((e) =>
    taken.has(e),
  );
  const chosen = effort && efforts.includes(effort) ? effort : undefined;
  // Pictures: only for an in-app model that reads them (the one picked here, the bot's
  // own, or, routed, any enabled one: the server sends a turn with pictures there).
  const seesPictures = model.pin
    ? Boolean(model.model?.images)
    : picked?.provider_id
      ? Boolean(picked.images)
      : providers.some((p) => p.enabled && p.images);
  const uploadImage = useUploadImage();
  const [pictures, setPictures] = useState<{ id: string; preview: string }[]>(
    [],
  );
  const [pictureNote, setPictureNote] = useState<string>();
  const pictureInput = useRef<HTMLInputElement>(null);
  const addPictures = async (files: File[]) => {
    const images = files.filter((f) => f.type.startsWith("image/"));
    if (!images.length) return;
    if (!seesPictures) {
      setPictureNote(
        t(
          "지금 고른 모델은 사진을 볼 수 없어요. 사진을 읽는 앱 안 모델(Qwen3.5, Gemma 4, LFM3-VL)을 연결하거나 그 모델을 쓰는 봇을 고르세요.",
          "The current model can't see pictures. Connect an in-app model that can (Qwen3.5, Gemma 4, LFM3-VL) or pick a bot that uses one.",
        ),
      );
      return;
    }
    setPictureNote(undefined);
    const room = MAX_PICTURES - pictures.length;
    if (images.length > room)
      setPictureNote(
        t(
          `사진은 한 번에 ${MAX_PICTURES}장까지 붙일 수 있어요.`,
          `You can attach up to ${MAX_PICTURES} pictures at a time.`,
        ),
      );
    for (const file of images.slice(0, Math.max(room, 0))) {
      try {
        const { id } = await uploadImage.mutateAsync(file);
        setPictures((now) => [
          ...now,
          { id, preview: URL.createObjectURL(file) },
        ]);
      } catch {
        return; // shown by uploadImage.error
      }
    }
  };
  const [body, setBody] = useState("");
  const [spoken, setSpoken] = useState<{
    before: string;
    raw: string;
    text: string;
    showRaw: boolean;
  }>();
  const [voiceNote, setVoiceNote] = useState<string>();
  const voice = useVoice((result) => {
    const before = body.trim() ? `${body.trimEnd()} ` : "";
    setBody(before + result.text);
    setSpoken(
      result.polished
        ? { before, raw: result.raw_text, text: result.text, showRaw: false }
        : undefined,
    );
    textareaRef.current?.focus();
  });
  useEffect(() => {
    if (answering) textareaRef.current?.focus();
  }, [answering, textareaRef]);
  const holding =
    body.trim() !== "" ||
    pictures.length > 0 ||
    answering !== null ||
    uploadImage.isPending ||
    upload.isPending ||
    voice.listening ||
    voice.phase !== "idle";
  // biome-ignore lint/correctness/useExhaustiveDependencies: the callback only sets a ref
  useLayoutEffect(() => onHolding(holding), [holding]);
  const swapSpoken = () => {
    if (!spoken) return;
    const showRaw = !spoken.showRaw;
    setBody(spoken.before + (showRaw ? spoken.raw : spoken.text));
    setSpoken({ ...spoken, showRaw });
    textareaRef.current?.focus();
  };
  useEffect(() => {
    const onShortcut = (event: globalThis.KeyboardEvent) => {
      if (
        !(event.metaKey || event.ctrlKey) ||
        event.altKey ||
        event.shiftKey ||
        event.key.toLowerCase() !== "e"
      )
        return;
      event.preventDefault();
      if (!voice.supported) {
        setVoiceNote(
          t(
            "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요.",
            "This browser doesn't support dictation. Try macOS Dictation (press Fn twice).",
          ),
        );
        return;
      }
      if (voice.listening) voice.stop();
      else voice.start();
    };
    window.addEventListener("keydown", onShortcut);
    return () => window.removeEventListener("keydown", onShortcut);
  }, [voice]);
  const { data: fullAuto } = useFullAuto();
  const navigate = useNavigate();
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const attach = (files: File[]) => {
    // Pictures go with the message when the model reads them; other files to 자료.
    const rest = seesPictures
      ? files.filter((f) => !f.type.startsWith("image/"))
      : files;
    if (seesPictures) void addPictures(files);
    if (rest.length && !upload.isPending) upload.mutate(rest);
  };
  const mode = MODES.find((m) => m.value === space.permission_mode) ?? MODES[1];
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const attached = answering ? [] : pictures;
    const text =
      body.trim() ||
      (attached.length
        ? t("(사진)", attached.length === 1 ? "(picture)" : "(pictures)")
        : "");
    if (!text || uploadImage.isPending) return;
    setBody("");
    setSpoken(undefined);
    setPictures((now) => (answering ? now : []));
    onAnswering(null);
    const sent = answering
      ? answering.send(text)
      : send({
          body: text,
          botId: botId === AUTO ? undefined : botId,
          effort: chosen,
          images: attached.map((p) => p.id),
          pin: model.pin,
        });
    // Not sent: the words (and pictures) come back, unless something new was typed.
    sent.catch(() => {
      setBody((now) => now || body.trim());
      setPictures((now) => (now.length ? now : attached));
      if (answering) onAnswering(answering);
    });
  };
  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      submit();
    } else if (event.key === "Escape" && answering) onAnswering(null);
  };
  const stopping = active && !body.trim() && !pictures.length;
  const round =
    "flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full transition-[background-color,color,scale] duration-150 active:scale-95 disabled:cursor-default disabled:bg-inset disabled:text-meta disabled:active:scale-100";
  return (
    <form
      onSubmit={submit}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null))
          setDragging(false);
      }}
      onDrop={(event) => {
        event.preventDefault();
        setDragging(false);
        attach([...event.dataTransfer.files]);
      }}
      className={`relative flex flex-col gap-1.5 px-3 pt-3 pb-2 ${dragging ? "rounded-[18px] ring-[3px] ring-cta/25" : ""}`}
    >
      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-[18px] bg-card/90 text-[13.5px] font-medium text-ink">
          {seesPictures
            ? t(
                `사진은 메시지에 붙이고, 다른 파일은 #${space.name} 자료로 올려요`,
                `Pictures go in your message, everything else to Files in #${space.name}`,
              )
            : t(
                `여기에 놓으면 #${space.name} 자료로 올려요`,
                `Drop to add to Files in #${space.name}`,
              )}
        </div>
      )}
      {answering && (
        <p className="rise-in m-0 flex items-center gap-2 px-1 text-[12px] text-text-2">
          <span className="min-w-0 flex-1 truncate">
            {t("답하는 중", "Answering")}: {answering.to}
          </span>
          <button
            type="button"
            aria-label={t("답하기 그만두기", "Cancel your answer")}
            title={t("답하기 그만두기 (Esc)", "Cancel your answer (Esc)")}
            className={btn.icon}
            onClick={() => onAnswering(null)}
          >
            <CloseIcon size={14} />
          </button>
        </p>
      )}
      {picked && !answering && (
        <p className="rise-in m-0 flex items-center gap-2 px-1 text-[12px] text-text-2">
          <BotDot color={botColor(bots, picked.id)} />
          <span className="min-w-0 flex-1 truncate">
            {t("답할 봇", "Answering bot")}: {picked.display_name}
          </span>
          <button
            type="button"
            aria-label={t(
              "봇 빼고 Argos에게 묻기",
              "Remove the bot and ask Argos",
            )}
            title={t("봇 빼고 Argos에게 묻기", "Remove the bot and ask Argos")}
            className={btn.icon}
            onClick={() => setBotId(AUTO)}
          >
            <CloseIcon size={14} />
          </button>
        </p>
      )}
      <textarea
        ref={textareaRef}
        aria-label={t("메시지", "Message")}
        rows={Math.min(8, body.split("\n").length)}
        value={body}
        onChange={(e) => {
          setBody(e.target.value);
          setSpoken(undefined);
        }}
        onKeyDown={onKey}
        onPaste={(event) => {
          const files = [...event.clipboardData.files].filter((f) =>
            f.type.startsWith("image/"),
          );
          if (!files.length || answering) return;
          event.preventDefault();
          void addPictures(files);
        }}
        placeholder={
          answering ? t("답을 적어 보내세요", "Write your answer") : placeholder
        }
        className="field-sizing-content block max-h-[min(220px,calc(100dvh-var(--titlebar,0px)-132px))] min-h-8 w-full resize-none border-0 bg-transparent px-1 text-[15px] leading-[1.6] text-text outline-none select-text placeholder:text-meta focus-visible:outline-none"
      />
      {voice.listening && (
        <p
          role="status"
          className="m-0 flex items-baseline gap-2 px-1 text-[12px]"
        >
          <span className="size-2 shrink-0 animate-pulse self-center rounded-full bg-step-5" />
          <span className="shrink-0 text-meta">
            {t(
              "듣는 중… 다시 누르거나 ⌘E로 멈춰요",
              "Listening… Click again or press ⌘E to stop",
            )}
          </span>
          <span className="min-w-0 truncate text-text">{voice.interim}</span>
        </p>
      )}
      {voice.phase !== "idle" && (
        <p
          role="status"
          className="m-0 flex items-center gap-2 px-1 text-[12px] text-meta"
        >
          <span className="size-2 shrink-0 rounded-full bg-step-5" />
          <span className="working-text">
            {voice.phase === "transcribing"
              ? t("받아쓰는 중…", "Transcribing…")
              : t("정리하는 중…", "Cleaning up…")}
          </span>
        </p>
      )}
      {spoken && (
        <p className="m-0 flex items-center gap-2 px-1 text-[12px] text-meta">
          {spoken.showRaw
            ? t("받아쓴 원문이에요", "This is the original transcript")
            : t("말버릇을 정리했어요", "Filler words removed")}
          <button
            type="button"
            className={`${reach} rounded-md px-1.5 py-0.5 text-[12px] text-text-2 underline underline-offset-2 hover:bg-inset hover:text-ink`}
            onMouseDown={(e) => e.preventDefault()}
            onClick={swapSpoken}
          >
            <span key={String(spoken.showRaw)} className="swap-in inline-block">
              {spoken.showRaw
                ? t("정리본 보기", "Show cleaned-up text")
                : t("원문 보기", "Show original")}
            </span>
          </button>
        </p>
      )}
      {(voice.error ?? voiceNote) && !voice.listening && (
        <p role="status" className="m-0 px-1 text-[12px] text-meta">
          {voice.error ?? voiceNote}
        </p>
      )}
      {(pictures.length > 0 || uploadImage.isPending) && (
        <ul className="m-0 flex list-none flex-wrap gap-2 px-1 py-0">
          {pictures.map((p, i) => (
            <li key={p.id} className="relative">
              <img
                src={p.preview}
                alt={t(`붙인 사진 ${i + 1}`, `Attached picture ${i + 1}`)}
                className="size-16 rounded-xl border border-line-soft object-cover"
              />
              <button
                type="button"
                aria-label={t(`사진 ${i + 1} 빼기`, `Remove picture ${i + 1}`)}
                className="absolute -top-1.5 -right-1.5 flex size-5 cursor-pointer items-center justify-center rounded-full before:absolute before:-inset-1 before:content-[''] bg-ink text-on-dark"
                onClick={() =>
                  setPictures((now) => now.filter((x) => x.id !== p.id))
                }
              >
                <CloseIcon size={10} />
              </button>
            </li>
          ))}
          {uploadImage.isPending && (
            <li className="flex size-16 items-center justify-center rounded-xl bg-inset text-[11px] text-meta">
              {t("올리는 중…", "Uploading…")}
            </li>
          )}
        </ul>
      )}
      {pictureNote && (
        <p role="status" className="m-0 px-1 text-[12px] text-meta">
          {pictureNote}
        </p>
      )}
      <ErrorText
        error={
          cancel.error ?? updateSpace.error ?? upload.error ?? uploadImage.error
        }
      />
      {(upload.isPending || upload.data) && (
        <p className="m-0 px-1 text-[12px] text-meta" aria-live="polite">
          {upload.isPending
            ? t(
                `파일 ${upload.variables?.length ?? ""}개를 자료로 올리는 중…`,
                upload.variables?.length === 1
                  ? "Uploading 1 file to Files…"
                  : `Uploading ${upload.variables?.length ?? ""} files to Files…`,
              )
            : t(
                `파일 ${upload.data?.length}개를 자료에 올렸어요. 색인이 끝나면 대화에서 찾아 쓸 수 있어요.`,
                upload.data?.length === 1
                  ? "Added 1 file to Files. You can ask about it once it's indexed."
                  : `Added ${upload.data?.length} files to Files. You can ask about them once they're indexed.`,
              )}
        </p>
      )}
      <input
        ref={pictureInput}
        type="file"
        accept="image/png,image/jpeg,image/webp,image/gif"
        multiple
        hidden
        data-testid="composer-pictures"
        onChange={(event) => {
          void addPictures([...(event.target.files ?? [])]);
          event.target.value = "";
        }}
      />
      <input
        ref={fileInput}
        type="file"
        multiple
        hidden
        data-testid="composer-files"
        onChange={(event) => {
          attach([...(event.target.files ?? [])]);
          event.target.value = "";
        }}
      />
      {/* One row at every width: only the model's name gives way. */}
      <div className="@container flex items-center gap-0.5">
        <SelectMenu<"file" | "picture">
          label={t("붙이기", "Attach")}
          title={t("파일이나 사진 붙이기", "Attach files or pictures")}
          icon={<PlusIcon size={18} />}
          up
          value={undefined}
          onChange={(what) =>
            (what === "file" ? fileInput : pictureInput).current?.click()
          }
          options={[
            {
              value: "file",
              label: t("파일을 자료로 올리기", "Upload to Files"),
              hint: t("끌어다 놓아도 돼요", "You can also drag and drop"),
              icon: <PaperclipIcon />,
              disabled: upload.isPending,
            },
            ...(seesPictures && !answering
              ? [
                  {
                    value: "picture" as const,
                    label: t("사진 붙이기", "Attach pictures"),
                    hint: t(
                      "붙여 넣거나 끌어다 놓아도 돼요",
                      "You can also paste or drag and drop",
                    ),
                    icon: <ImageIcon />,
                    disabled:
                      uploadImage.isPending || pictures.length >= MAX_PICTURES,
                  },
                ]
              : []),
          ]}
        />
        <SelectMenu
          label={t(
            `도구 실행 권한: ${mode.label}`,
            `Tool permissions: ${mode.label}`,
          )}
          title={t(
            `도구 실행 권한: ${mode.label}`,
            `Tool permissions: ${mode.label}`,
          )}
          icon={
            mode.value === "full_auto" ? (
              <span className="flex size-7 items-center justify-center rounded-lg bg-warn/20 text-warn">
                <ForwardIcon />
              </span>
            ) : (
              mode.icon
            )
          }
          up
          disabled={updateSpace.isPending}
          value={mode.value}
          onChange={(permission_mode) =>
            updateSpace.mutate({ spaceId: space.id, body: { permission_mode } })
          }
          options={lockFullAuto(MODES, fullAuto?.allowed, () =>
            navigate(FULL_AUTO_SETTING),
          )}
        />
        {/* Private turns stay on this Mac or my network (LAN), never the cloud. */}
        {space.private && (
          <span
            role="img"
            aria-label={t("비공개 · 클라우드 안 씀", "Private · no cloud")}
            title={t(
              "비공개 · 클라우드 안 씀: 이 Mac이나 내 네트워크의 모델만 써요",
              "Private · No cloud: only uses models on this Mac or your network",
            )}
            className="flex h-8 shrink-0 items-center gap-1.5 px-1.5 text-[12px] whitespace-nowrap text-text-2"
          >
            <LockIcon size={14} />
            <span className="hidden @lg:inline">
              {t("비공개 · 클라우드 안 씀", "Private · no cloud")}
            </span>
          </span>
        )}
        <div className="flex min-w-0 flex-1 justify-end">
          {providers.some((p) => p.enabled) && (
            <ModelPicker
              space={space}
              providers={providers}
              bots={bots}
              bot={picked}
              onBot={(id) => setBotId(id ?? AUTO)}
              chosen={model}
              efforts={efforts}
              effort={chosen}
              effortDefault={answers?.effort_default}
              onEffort={setEffort}
            />
          )}
        </div>
        <ContextRing runs={runs} pin={model.pin} />
        <button
          type="button"
          aria-label={t("받아쓰기", "Dictate")}
          aria-pressed={voice.listening}
          aria-disabled={!voice.supported}
          title={
            !voice.supported
              ? t(
                  "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요.",
                  "This browser doesn't support dictation. Try macOS Dictation (press Fn twice).",
                )
              : voice.local
                ? t(
                    "누르거나 ⌘E로 받아쓰기를 시작하고 멈춰요 (이 Mac의 모델로 받아써요 · 소리는 저장하지 않아요)",
                    "Click or press ⌘E to start or stop dictation (uses a model on this Mac · audio isn't saved)",
                  )
                : t(
                    "누르거나 ⌘E로 받아쓰기를 시작하고 멈춰요 (소리는 저장하지 않아요)",
                    "Click or press ⌘E to start or stop dictation (audio isn't saved)",
                  )
          }
          className={`inline-flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full select-none transition-colors ${
            voice.listening
              ? "bg-cta text-on-cta shadow-raised"
              : "text-text-3 hover:bg-inset hover:text-ink"
          } ${voice.supported ? "" : "cursor-not-allowed opacity-50"}`}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            if (!voice.supported) {
              setVoiceNote(
                t(
                  "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요.",
                  "This browser doesn't support dictation. Try macOS Dictation (press Fn twice).",
                ),
              );
              return;
            }
            if (voice.listening) voice.stop();
            else voice.start();
          }}
        >
          <span key={String(voice.listening)} className="icon-in">
            {voice.listening ? <StopIcon size={18} /> : <MicIcon />}
          </span>
        </button>
        {stopping ? (
          <button
            type="button"
            aria-label={t("중지", "Stop")}
            title={t("답 쓰기 멈추기", "Stop this answer")}
            className={`${round} bg-step-5 text-on-dark`}
            disabled={cancel.isPending}
            onClick={() => cancel.mutate(active.id)}
          >
            <span key="stop" className="icon-in">
              <StopIcon />
            </span>
          </button>
        ) : (
          <button
            type="submit"
            aria-label={t("보내기", "Send")}
            title={t(
              "보내기 (Enter, 줄바꿈은 Shift+Enter)",
              "Send (Enter, or Shift+Enter for a new line)",
            )}
            className={`${round} bg-cta text-on-cta`}
            disabled={
              (!body.trim() && !pictures.length) || uploadImage.isPending
            }
          >
            <span key="send" className="icon-in">
              <ArrowUpIcon size={17} />
            </span>
          </button>
        )}
      </div>
    </form>
  );
}

/** A conversation unused for this long gives way to a new one when the user comes back. */
const IDLE_MS = 6 * 60 * 60 * 1000;

/** Starts a new conversation in place of an idle one, only at the moments the user comes
 * to the space: it opens, or the window is shown or focused again. Never while `busy`
 * (something unsent, voice, a link being opened) or while its run is not finished. */
function useFreshAfterIdle(spaceId: string, busy: () => boolean) {
  const queryClient = useQueryClient();
  const isBusy = useRef(busy);
  isBusy.current = busy;
  useEffect(() => {
    let left = false; // the page lost the focus to another window
    let gone = false;
    const check = async () => {
      const id = conversation(spaceId);
      const keep = () =>
        gone ||
        isBusy.current() ||
        conversation(spaceId) !== id ||
        Date.now() - openedAt(spaceId) <= IDLE_MS;
      if (id === "new" || keep()) return;
      try {
        // Asked now: what is cached may be from before the window was hidden.
        const [threads, runs] = await Promise.all([
          queryClient.fetchQuery(threadsQuery(spaceId)),
          queryClient.fetchQuery(threadRunsQuery(spaceId, id)),
        ]);
        const last = threads.find((t) => t.id === id)?.last_at;
        if (keep() || runs.some((r) => ACTIVE.has(r.status))) return;
        if (last && Date.now() - new Date(last).getTime() <= IDLE_MS) return;
        setConversation(spaceId, "new");
      } catch {
        // The server did not answer: the conversation stays until the next look.
      }
    };
    const onShow = () => {
      if (document.visibilityState === "visible") void check();
    };
    const onBlur = () => {
      // Into an artifact's frame is still this page.
      left = !(document.activeElement instanceof HTMLIFrameElement);
    };
    const onFocus = () => {
      if (left) void check();
      left = false;
    };
    void check();
    document.addEventListener("visibilitychange", onShow);
    window.addEventListener("blur", onBlur);
    window.addEventListener("focus", onFocus);
    return () => {
      gone = true;
      document.removeEventListener("visibilitychange", onShow);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("focus", onFocus);
    };
  }, [spaceId, queryClient]);
}

const NEW_CONVERSATION = "argos:new-conversation";
/** The space a new conversation was asked for (⌘N) and whose chat has not started it yet. */
let wanted: string | undefined;

/** What the button "새 대화" does, from outside the chat: at once, or when it opens. */
export function newConversation(spaceId: string) {
  wanted = spaceId;
  window.dispatchEvent(new Event(NEW_CONVERSATION));
}

/** Conversations listed under an empty new one; the menu has all of them. */
const RECENT = 3;

/** The space's conversation: messages, streaming replies, tool steps and approvals. */
export function SpaceChat({
  space,
  placeholder = t(
    `#${space.name}에서 Argos에게 물어보거나 부탁해 보세요`,
    `Ask Argos anything in #${space.name}`,
  ),
  empty = t(
    "아직 대화가 없어요. 아래 입력창에 물어보거나 할 일을 적어 보세요.",
    "No conversations yet. Ask a question or write down a task below.",
  ),
  asks,
  fromTop = false,
  beside,
}: {
  space: Space;
  placeholder?: string;
  empty?: string;
  /** What waits for the user above the composer; the space's own decisions if left out. */
  asks?: Ask[];
  /** Starts at the top of the page, not at the last message. */
  fromTop?: boolean;
  /** Next to an open draft; which of the two a phone shows. */
  beside?: "chat" | "draft";
}) {
  const linked = useMessageLink();
  const { data: messages = [], isLoading } = useMessages(space.id);
  const thread = useConversation(space.id);
  const setThread = (id: string) => setConversation(space.id, id);
  const { data: threads = [], isLoading: listing } = useThreads(space.id);
  const { data: runs = [], isLoading: loadingRuns } = useThreadRuns(space.id);
  const { data: approvals = [] } = useApprovals();
  const { data: providers } = useProviders();
  const { data: router } = useRouterConfig();
  const send = useSendMessage(space.id);
  const [answering, setAnswering] = useState<Answering | null>(null);
  const holding = useRef(false);
  const textarea = useRef<HTMLTextAreaElement>(null);
  useFreshAfterIdle(
    space.id,
    () => linked || send.isPending || holding.current,
  );
  const startNew = () => {
    setThread("new");
    // What is typed stays, and now starts the new conversation.
    setAnswering(null);
    textarea.current?.focus({ preventScroll: true });
  };
  // biome-ignore lint/correctness/useExhaustiveDependencies: startNew only uses setters and the space's id
  useEffect(() => {
    const take = () => {
      if (wanted !== space.id) return;
      wanted = undefined;
      startNew();
    };
    take();
    window.addEventListener(NEW_CONVERSATION, take);
    return () => window.removeEventListener(NEW_CONVERSATION, take);
  }, [space.id]);
  const follow = useFollowEnd(!fromTop);
  const [rowMark, rowPassed] = usePassed();
  // Another conversation (the menu, a link, an answer sent) opens at its last message.
  const seen = useRef(linked ? "" : thread);
  // biome-ignore lint/correctness/useExhaustiveDependencies: only when it changes
  useEffect(() => {
    if (linked) seen.current = "";
    else if (seen.current !== thread) {
      seen.current = thread;
      follow.end();
    }
  }, [thread, linked]);
  const laptop = useBrowserMini(space.id);
  const aside = useLaptopRoom(laptop, follow.content);
  const byId = new Map(runs.map((r) => [r.id, r]));
  const byMessage = new Map(runs.map((r) => [r.message_id, r]));
  const replied = new Set(messages.map((m) => m.run_id).filter(Boolean));
  const here = new Set(messages.map((m) => m.id));
  const active = runs.find(
    (r) =>
      !replied.has(r.id) &&
      ACTIVE.has(r.status) &&
      here.has(r.message_id ?? ""),
  );
  const noModel = providers !== undefined && !providers.some((p) => p.enabled);
  // An active run shows its own requests in the conversation.
  const waiting: Ask[] = (
    asks ??
    approvals
      .filter(
        (a) =>
          a.action === "decision" &&
          (a.payload_json as DecisionPayload).space_id === space.id,
      )
      .map((a) => ({
        id: a.id,
        runId: a.run_id,
        card: <ApprovalCard approval={a} />,
      }))
  ).filter((ask) => !ask.runId || ask.runId !== active?.id);
  const elsewhere = approvals.filter(
    (a) =>
      !waiting.some((ask) => ask.id === a.id) &&
      (!a.run_id || a.run_id !== active?.id),
  ).length;
  const post = (message: Parameters<typeof send.mutateAsync>[0]) => {
    const sent = send.mutateAsync(message);
    // After the message is drawn.
    setTimeout(follow.end);
    return sent;
  };

  // The strong tier from settings → 라우터. Not offered when the turn already ran there,
  // or when it must stay off the cloud (private space or sensitive text).
  const strong = router?.tiers?.strong_cloud;
  const strongProvider = providers?.find((p) => p.id === strong?.provider_id);
  const escalateFor = (run?: Run): Escalate | undefined => {
    if (!run || !strong || !strongProvider?.enabled) return undefined;
    const d = (run.router_decision_json ?? {}) as Decision;
    const model = strong.model_id ?? strongProvider.model_id;
    if (run.provider_id === strong.provider_id && run.model_id === model)
      return undefined;
    if (strongProvider.locality === "cloud" && (space.private || d.private))
      return undefined;
    const question = messages.find((m) => m.id === run.message_id)?.body;
    if (!question) return undefined;
    return {
      label: `${strongProvider.name} · ${model}`,
      pending: send.isPending,
      onClick: () =>
        void post({
          body: question,
          pin: { provider_id: strong.provider_id, model_id: strong.model_id },
        }).catch(() => {}),
    };
  };

  // The conversation's column, for what is drawn over the page (`page` in SpacePage).
  const chatColumn = beside
    ? `${column.replace("max-w-[840px]", "max-w-[1440px]")} ${beside === "draft" ? "max-md:hidden" : ""}`
    : column;
  const half = beside ? "-mx-2 md:mr-0 md:w-1/2" : "-mx-2";
  // On Today the slim bar is behind the row, so only its right end is painted there, or
  // all of it when there is no room for both.
  const rowBox = `top-row pointer-events-none @container z-5 flex has-[[aria-expanded=true]]:z-20 h-11 shrink-0 justify-end ${fromTop ? "" : "bg-page after:absolute after:inset-x-0 after:top-full after:h-3 after:bg-[linear-gradient(var(--page),transparent)]"}`;
  const row = (
    <div className="top-bar glass glass-under pointer-events-auto flex h-[43px] max-w-full min-w-0 items-center justify-end gap-2 bg-[linear-gradient(to_right,transparent,var(--page)_24px)] pr-2 pl-8 md:in-data-folded:pl-16 @max-xl:w-full @max-xl:bg-page">
      <div className="min-w-0">
        <SelectMenu
          pill
          end
          label={t("대화", "Conversation")}
          placeholder={t("새 대화", "New conversation")}
          value={thread}
          options={[
            ...(thread === "new"
              ? [{ value: "new", label: t("새 대화", "New conversation") }]
              : []),
            ...threads.map((t) => ({
              value: t.id,
              label: t.title,
              hint: formatTime(t.last_at),
            })),
          ]}
          onChange={setThread}
        />
      </div>
      {thread !== "new" && (
        <button type="button" className={btn.outline} onClick={startNew}>
          <PlusIcon size={14} />
          {t("새 대화", "New conversation")}
        </button>
      )}
    </div>
  );

  return (
    <>
      <section
        ref={follow.content}
        aria-label={t("대화", "Conversation")}
        className="flex grow flex-col gap-4"
      >
        {noModel && (
          <div
            role="note"
            className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-2xl border border-line-soft bg-inset px-4 py-3 text-[13.5px]"
          >
            <span className="min-w-0 flex-1 text-balance break-keep text-text">
              {t(
                "아직 연결된 모델이 없어요. 모델을 하나 연결하면 바로 대화할 수 있어요.",
                "No model is connected yet. Connect one to start chatting.",
              )}
            </span>
            <Link
              to="/settings?tab=models"
              className={`${btn.outline} forward-link h-8`}
            >
              {t("모델 연결하기", "Connect a model")}
              <span className="max-sm:hidden" aria-hidden="true">
                →
              </span>
            </Link>
          </div>
        )}
        {threads.length > 0 && (
          <>
            <div ref={rowMark} aria-hidden="true" className="-mb-[17px] h-px" />
            {/* Once at the top it is drawn in the layer that does not scroll; this one
                keeps its place, and covers the frame until the layer has it. */}
            <div
              className={`${rowBox} sticky top-0 -mx-2 ${rowPassed ? "invisible" : ""}`}
            >
              {row}
            </div>
            {rowPassed && (
              <Floating>
                <div className={`${chatColumn} absolute inset-x-0 top-0 z-20`}>
                  <div className={`${rowBox} relative ${half}`}>{row}</div>
                </div>
              </Floating>
            )}
          </>
        )}
        <div className={`flex flex-col gap-4 ${pastLaptop}`}>
          {/* All at once: the row above and the replies' details would move the messages. */}
          {isLoading || listing || loadingRuns || linked ? (
            <Skeleton />
          ) : messages.length === 0 ? (
            <div className="content-in flex flex-col items-center gap-4 py-6">
              <p className="m-0 text-center text-[13.5px] text-meta">{empty}</p>
              {thread === "new" && threads.length > 0 && (
                <section
                  aria-label={t("지난 대화", "Past conversations")}
                  className="flex w-full max-w-[420px] flex-col"
                >
                  <h2 className="m-0 px-2 pb-1 text-[12px] font-medium text-text-3">
                    {t("지난 대화", "Past conversations")}
                  </h2>
                  {threads.slice(0, RECENT).map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      className="flex h-9 cursor-pointer items-center gap-3 rounded-lg border-0 bg-transparent px-2 text-left text-[13.5px] text-text-2 transition-colors hover:bg-inset hover:text-ink"
                      onClick={() => setThread(t.id)}
                    >
                      <span className="min-w-0 flex-1 truncate">{t.title}</span>
                      <span className="shrink-0 text-[12px] text-meta">
                        {formatTime(t.last_at)}
                      </span>
                    </button>
                  ))}
                </section>
              )}
            </div>
          ) : (
            <ol className="content-in m-0 flex list-none flex-col gap-6 p-0">
              {messages.map((message) => {
                if (message.role === "assistant")
                  return (
                    <li key={message.id}>
                      <Reply
                        message={message}
                        run={byId.get(message.run_id ?? "")}
                        escalate={escalateFor(byId.get(message.run_id ?? ""))}
                      />
                    </li>
                  );
                const run = byMessage.get(message.id);
                return (
                  <li key={message.id} className="flex flex-col gap-6">
                    {(message.images ?? []).length > 0 && (
                      <ul className="m-0 -mb-4 flex max-w-[80%] list-none flex-wrap justify-end gap-2 self-end p-0">
                        {(message.images ?? []).map((id, i) => (
                          <li key={id}>
                            <a
                              href={imageUrl(id)}
                              target="_blank"
                              rel="noreferrer"
                              onClick={(e) => {
                                if (!inDesktopApp()) return; // the app's webview opens no new windows
                                e.preventDefault();
                                void openExternal(
                                  new URL(imageUrl(id), window.location.href)
                                    .href,
                                );
                              }}
                            >
                              <img
                                src={imageUrl(id)}
                                alt={t(
                                  `보낸 사진 ${i + 1}`,
                                  `Sent picture ${i + 1}`,
                                )}
                                className="max-h-48 max-w-60 rounded-2xl border border-line-soft object-cover"
                              />
                            </a>
                          </li>
                        ))}
                      </ul>
                    )}
                    <p
                      className={`${isUnsent(message) ? "sent-in" : ""} m-0 max-w-[80%] self-end rounded-2xl rounded-br-md bg-inset px-4 py-2.5 text-[15px] break-keep wrap-anywhere whitespace-pre-wrap text-text select-text`}
                    >
                      {message.body}
                    </p>
                    {!run && send.isPending && message === messages.at(-1) && (
                      <p
                        className="rise-in m-0 text-[13.5px] text-meta"
                        aria-live="polite"
                      >
                        <span className="working-text">
                          {t("생각하는 중…", "Thinking…")}
                        </span>
                      </p>
                    )}
                    {run && !replied.has(run.id) && ACTIVE.has(run.status) && (
                      <PendingReply run={run} approvals={approvals} />
                    )}
                    {run &&
                      !replied.has(run.id) &&
                      (run.status === "error" ||
                        run.status === "cancelled") && (
                        <Failed
                          run={run}
                          escalate={
                            run.status === "error"
                              ? escalateFor(run)
                              : undefined
                          }
                        />
                      )}
                  </li>
                );
              })}
            </ol>
          )}
          {/* No room beside the messages: under the last one, for the laptop above the
            composer. */}
          {laptop && !aside && <div aria-hidden="true" className="h-36" />}
        </div>
      </section>
      {/* The room the composer takes at the end of the page. */}
      <div
        aria-hidden="true"
        className="-mt-2 h-[calc(var(--dock,0px)-env(safe-area-inset-bottom))] shrink-0"
      />
      <Floating>
        <div className={`${chatColumn} absolute inset-x-0 bottom-0 z-10`}>
          <div
            ref={follow.dock}
            className={`${half} dock pointer-events-auto relative flex flex-col gap-1.5 bg-[linear-gradient(transparent,var(--page)_24px)] px-2 pt-6 pb-[calc(16px+env(safe-area-inset-bottom))] max-md:pb-[calc(12px+env(safe-area-inset-bottom))]`}
          >
            <button
              type="button"
              aria-label={t("맨 아래로", "Scroll to bottom")}
              title={t("맨 아래로", "Scroll to bottom")}
              hidden={!follow.away}
              className={`clear-motion glass absolute -top-4 ${laptop && !aside ? "left-3/4" : "left-1/2"} inline-flex size-9 -translate-x-1/2 cursor-pointer items-center justify-center rounded-full border border-line-soft bg-card text-text-2 shadow-raised hover:text-ink`}
              onClick={(event) => {
                // Chrome drops the smooth scroll when the focused button hides on the way.
                event.currentTarget.blur();
                follow.end();
              }}
            >
              <span className="rotate-180">
                <ArrowUpIcon size={16} />
              </span>
            </button>
            <div className="desk glass glass-under relative rounded-[18px] border border-line-soft bg-card shadow-lift transition-[border-color] duration-150 focus-within:border-step-3">
              <BrowserMini spaceId={space.id} aside={aside} />
              <AnswerContext value={setAnswering}>
                <DecisionTray asks={waiting} />
              </AnswerContext>
              <Composer
                space={space}
                active={active}
                runs={runs}
                placeholder={placeholder}
                send={post}
                answering={answering}
                onAnswering={setAnswering}
                onHolding={(now) => {
                  holding.current = now;
                }}
                textareaRef={textarea}
              />
            </div>
            <ErrorText error={send.error} />
            {elsewhere > 0 && (
              <p className="m-0 px-2 text-[12px] text-meta">
                {t(
                  <>
                    승인을 기다리는 요청 {elsewhere}개 ·{" "}
                    <Link to="/approvals">승인 대기에서 보기</Link>
                  </>,
                  <>
                    {elsewhere === 1
                      ? "1 request needs"
                      : `${elsewhere} requests need`}{" "}
                    approval · <Link to="/approvals">See in Approvals</Link>
                  </>,
                )}
              </p>
            )}
          </div>
        </div>
      </Floating>
    </>
  );
}
