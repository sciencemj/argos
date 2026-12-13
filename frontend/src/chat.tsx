import {
  type FormEvent,
  type KeyboardEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { Link, useSearchParams } from "react-router";
import { useStreamText } from "./agentStream";
import {
  type Approval,
  type ChatMessage,
  type PermissionMode,
  type Run,
  type RunStep,
  type Space,
  useApprovals,
  useBots,
  useCancelRun,
  useMessages,
  useProviders,
  useResolveApproval,
  useRouterConfig,
  useRuns,
  useSendMessage,
  useUpdateSpace,
  useUploadFiles,
} from "./api";
import { type ArtifactKind, ArtifactView } from "./artifact";
import { OpenDraftButton, paragraphs } from "./DraftPanel";
import { ArrowUpIcon, MicIcon, PaperclipIcon, StopIcon } from "./icons";
import { Markdown } from "./markdown";
import {
  btn,
  Chip,
  card,
  ErrorText,
  localityLabel,
  SelectMenu,
  Skeleton,
} from "./ui";
import { useVoice } from "./voice";

export const TOOL_LABEL: Record<string, string> = {
  list_spaces: "스페이스 보기",
  list_tasks: "할 일 보기",
  create_task: "할 일 추가",
  update_task: "할 일 수정",
  delete_task: "할 일 삭제",
  list_events: "일정 보기",
  create_event: "일정 추가",
  update_event: "일정 수정",
  delete_event: "일정 삭제",
  remember: "기억하기",
  recall: "기억 찾기",
  search_knowledge: "문서 찾기",
  render_artifact: "아티팩트 그리기",
  os_context: "최근 맥락 보기",
  create_draft: "초안 만들기",
  propose_draft_edit: "초안 수정 제안",
};

const toolLabel = (name?: string | null) =>
  name ? (TOOL_LABEL[name] ?? name) : "도구";

const MODE_ORDER: readonly PermissionMode[] = ["auto_edit", "ask", "full_auto"];

const MODE_LABEL: Record<PermissionMode, string> = {
  ask: "매번 묻기",
  auto_edit: "자동 편집",
  full_auto: "전부 자동",
};

const ADAPTER_LABEL: Record<string, string> = {
  tev: "Tev1",
  custom_model: "라우터",
  rule: "규칙",
  pinned: "직접 선택",
};

const ACTIVE = new Set(["queued", "running", "waiting_approval"]);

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
};

/** Where the turn ran, as one quiet chip ("이 기기", "클라우드 · 대체"); who routed it,
 * the provider, model and reason are in the tooltip. */
export function RouterBadge({ run }: { run: Run }) {
  const d = (run.router_decision_json ?? {}) as Decision;
  const who = ADAPTER_LABEL[d.adapter ?? ""] ?? d.adapter ?? "라우터";
  const title = [
    `${who}${d.source === "fallback" ? " (대체)" : ""}`,
    d.provider_name,
    d.model_id,
    d.reason,
  ]
    .filter(Boolean)
    .join(" · ");
  const notes = [
    d.source === "fallback" && "대체",
    d.downgraded && "예산 한도로 로컬",
  ].filter(Boolean);
  return (
    <span
      title={title}
      className={`self-start rounded-full bg-inset px-[9px] py-0.5 text-[11.5px] font-medium whitespace-nowrap ${
        d.locality === "cloud" ? "text-warn" : "text-text-2"
      }`}
    >
      {[localityLabel(d.locality ?? "") || "모델", ...notes].join(" · ")}
    </span>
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
            <span className="mr-1 font-mono text-[11px] text-meta">{key}</span>
          )}
          <span className="text-text-2">{show(value)}</span>
        </span>
      ))}
    </span>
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
      ? [{ id: result.id, title: result.title ?? "초안" }]
      : [];
  });
  return (
    <>
      {spaceId &&
        artifacts.map((step) => {
          const args = step.args_json as ArtifactArgs;
          const title = String(args.title ?? "아티팩트");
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
            className="flex items-center gap-2 rounded-2xl border border-line-soft bg-card px-3 py-2 text-[13px]"
          >
            <Chip>초안</Chip>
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
      <details className="text-[12.5px] text-text-2">
        <summary className="cursor-pointer text-meta">
          도구 {calls.length}번 사용
        </summary>
        <ol className="m-0 mt-2 flex list-none flex-col gap-1.5 p-0">
          {calls.map((step, index) => {
            const result = results[index]?.result_json as
              | { error?: string }
              | undefined;
            return (
              <li key={step.id} className="flex flex-wrap items-baseline gap-2">
                <Chip>{toolLabel(step.tool_name)}</Chip>
                <Args args={step.args_json} />
                <span className={result?.error ? "text-danger" : "text-meta"}>
                  {result === undefined
                    ? "실행 중…"
                    : result.error
                      ? "실패"
                      : "완료"}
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

/** An agent's question with its evidence and 2-5 choices (action "decision"). Picking
 * one posts it into the space it was asked in, where the agent carries on. */
function DecisionCard({ approval }: { approval: Approval }) {
  const resolve = useResolveApproval();
  const [note, setNote] = useState("");
  const payload = approval.payload_json as DecisionPayload;
  const who = payload.actor?.replace(/^agent:/, "");
  const busy = resolve.isPending;
  // One answer per card even on a fast double click (before `busy` re-renders);
  // the server refuses a second one anyway (409).
  const sent = useRef(false);
  const answer = (body: {
    approve: boolean;
    choice?: string;
    note?: string;
  }) => {
    if (sent.current) return;
    sent.current = true;
    resolve.mutate(
      { id: approval.id, ...body },
      { onError: () => (sent.current = false) },
    );
  };
  const pick = (choice: string) => answer({ approve: true, choice });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (note.trim()) answer({ approve: true, note: note.trim() });
  };
  return (
    <section
      aria-label={`결정 요청: ${payload.question ?? ""}`}
      className="lift-card flex flex-col gap-2 rounded-2xl bg-inset p-3"
    >
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <span className="font-medium text-cta">결정 요청</span>
        {who && <Chip>{who}</Chip>}
        {approval.task_title && payload.space_id && (
          <Link
            to={`/s/${payload.space_id}?tab=tasks`}
            className="min-w-0 truncate text-[12.5px] text-text-3 hover:text-ink"
          >
            할 일 · {approval.task_title}
          </Link>
        )}
      </div>
      <p className="m-0 text-[14px] font-medium text-ink">{payload.question}</p>
      {payload.context && (
        <p className="m-0 text-[13px] whitespace-pre-wrap text-text-2 select-text">
          {payload.context}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {(payload.options ?? []).map((option, i) => {
          const recommended = i === payload.recommended;
          return (
            <button
              key={option}
              type="button"
              className={recommended ? btn.cta : btn.outline}
              disabled={busy}
              onClick={() => pick(option)}
            >
              {option}
              {recommended && (
                <span className="text-[11.5px] font-normal opacity-80">
                  추천
                </span>
              )}
            </button>
          );
        })}
      </div>
      <form onSubmit={submit} className="flex items-center gap-2">
        <input
          aria-label="직접 답하기"
          placeholder="직접 답하기"
          className="h-8 min-w-0 flex-1 rounded-full border border-line bg-card px-3 text-[13px] text-text outline-none focus:border-ink"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <button
          type="submit"
          className={`${btn.outline} h-8`}
          disabled={busy || !note.trim()}
        >
          보내기
        </button>
        <button
          type="button"
          className={`${btn.ghost} h-8`}
          disabled={busy}
          onClick={() => answer({ approve: false })}
        >
          정하지 않음
        </button>
      </form>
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
  const who = payload.actor?.replace(/^agent:/, "");
  return (
    <div className="lift-card flex flex-col gap-2 rounded-2xl bg-inset p-3">
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <span className="font-medium text-danger">승인 대기</span>
        <span className="text-ink">{toolLabel(payload.tool)}</span>
        {who && <Chip>{who} 요청</Chip>}
      </div>
      {payload.title ? (
        <p className="m-0 text-[13.5px] text-text">{payload.title}</p>
      ) : (
        <Args args={payload.args} />
      )}
      <ErrorText error={resolve.error} />
      <div className="flex justify-end gap-2">
        <button
          type="button"
          className={btn.ghost}
          disabled={resolve.isPending}
          onClick={() => resolve.mutate({ id: approval.id, approve: false })}
        >
          거절
        </button>
        <button
          type="button"
          className={destructive ? btn.danger : btn.outline}
          disabled={resolve.isPending}
          onClick={() => resolve.mutate({ id: approval.id, approve: true })}
        >
          승인
        </button>
      </div>
    </div>
  );
}

function PendingReply({ run, approvals }: { run: Run; approvals: Approval[] }) {
  const text = useStreamText(run.id);
  const waiting = approvals.filter((a) => a.run_id === run.id);
  return (
    <div className="flex flex-col gap-2">
      <RouterBadge run={run} />
      {text ? (
        <div className="content-in">
          <Markdown text={text} />
        </div>
      ) : (
        <p
          className="working-text m-0 self-start text-[13px] text-meta"
          aria-live="polite"
        >
          {run.status === "queued" ? "차례를 기다리는 중…" : "답을 쓰는 중…"}
        </p>
      )}
      <Steps steps={run.steps ?? []} spaceId={run.space_id} />
      {waiting.map((a) => (
        <ApprovalCard key={a.id} approval={a} />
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
      className={`${btn.ghost} h-8 self-start px-2 text-[12.5px]`}
      title={`${escalate.label}로 다시 답해요`}
      disabled={escalate.pending}
      onClick={escalate.onClick}
    >
      더 강한 모델로 다시 답하기
    </button>
  );
}

/** A reply's first line, without Markdown marks, as its draft's title. */
const draftTitle = (body: string) =>
  (body.trim().split("\n")[0] ?? "")
    .replace(/^[#>*\-\s]+|[*_`]/g, "")
    .slice(0, 80) || "초안";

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
      {run && <RouterBadge run={run} />}
      <Markdown text={message.body} />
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

function Failed({ run, escalate }: { run: Run; escalate?: Escalate }) {
  return (
    <div className="flex flex-col gap-2">
      <RouterBadge run={run} />
      <p
        className={`m-0 text-[13px] ${run.status === "cancelled" ? "text-meta" : "text-danger"}`}
      >
        {run.status === "cancelled"
          ? "중지했어요."
          : "답을 만들지 못했어요. 모델 연결을 확인해 주세요."}
      </p>
      <Steps steps={run.steps ?? []} spaceId={run.space_id} />
      <EscalateButton escalate={escalate} />
    </div>
  );
}

const AUTO = "auto";
const pill =
  "inline-flex h-8 shrink-0 items-center rounded-full bg-inset px-3 text-[12px] font-medium whitespace-nowrap text-text-2";

/** The chat composer: an elevated card with a growing textarea and a bottom bar (attach,
 * who answers and how on the left; send, or stop while a reply is being written, on the
 * right). Files attached or dropped go to the space's 자료 (knowledge), where the agent
 * can search them. */
function Composer({
  space,
  active,
  placeholder,
}: {
  space: Space;
  active?: Run;
  placeholder: string;
}) {
  const send = useSendMessage(space.id);
  const cancel = useCancelRun();
  const updateSpace = useUpdateSpace();
  const upload = useUploadFiles(space.id);
  const { data: bots = [] } = useBots();
  const [params] = useSearchParams();
  // ?bot=<id> (the command bar, a bot in the sidebar) picks that bot.
  const botParam = params.get("bot");
  const [botId, setBotId] = useState(botParam ?? AUTO);
  useEffect(() => {
    if (botParam) setBotId(botParam);
  }, [botParam]);
  const [body, setBody] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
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
          "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요.",
        );
        return;
      }
      if (voice.listening) voice.stop();
      else voice.start();
    };
    window.addEventListener("keydown", onShortcut);
    return () => window.removeEventListener("keydown", onShortcut);
  }, [voice]);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const attach = (files: File[]) => {
    if (files.length && !upload.isPending) upload.mutate(files);
  };
  const currentMode: PermissionMode =
    (space.permission_mode as PermissionMode | null) ?? "auto_edit";
  const cycleMode = () => {
    const next =
      MODE_ORDER[(MODE_ORDER.indexOf(currentMode) + 1) % MODE_ORDER.length];
    updateSpace.mutate({ spaceId: space.id, body: { permission_mode: next } });
  };
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const text = body.trim();
    if (!text || send.isPending) return;
    send.mutate(
      { body: text, botId: botId === AUTO ? undefined : botId },
      {
        onSuccess: () => {
          setBody("");
          setSpoken(undefined);
        },
      },
    );
  };
  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      submit();
    }
  };
  const stopping = active && !body.trim();
  const round =
    "flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full shadow-raised disabled:cursor-default disabled:opacity-40";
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
      className={`${card} relative flex flex-col gap-2 px-4 pt-3.5 pb-2.5 shadow-lift transition-[border-color,box-shadow] focus-within:border-step-3 focus-within:ring-[3px] focus-within:ring-cta/25 ${
        dragging ? "border-cta ring-[3px] ring-cta/25" : ""
      }`}
    >
      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-3xl bg-card/90 text-[13.5px] font-medium text-ink">
          여기에 놓으면 #{space.name} 자료로 올려요
        </div>
      )}
      <textarea
        ref={textareaRef}
        aria-label="메시지"
        rows={Math.min(8, Math.max(2, body.split("\n").length))}
        value={body}
        onChange={(e) => {
          setBody(e.target.value);
          setSpoken(undefined);
        }}
        onKeyDown={onKey}
        placeholder={placeholder}
        className="block w-full resize-none border-0 bg-transparent px-1 text-[15px] leading-[1.6] text-text outline-none select-text placeholder:text-meta focus-visible:outline-none"
      />
      {voice.listening && (
        <p
          role="status"
          className="m-0 flex items-baseline gap-2 px-1 text-[12.5px]"
        >
          <span className="size-2 shrink-0 animate-pulse self-center rounded-full bg-cta" />
          <span className="shrink-0 text-meta">
            듣는 중… 다시 누르거나 ⌘E로 멈춰요
          </span>
          <span className="min-w-0 truncate text-text">{voice.interim}</span>
        </p>
      )}
      {voice.phase !== "idle" && (
        <p
          role="status"
          className="m-0 flex items-center gap-2 px-1 text-[12.5px] text-meta"
        >
          <span className="size-2 shrink-0 rounded-full bg-cta" />
          <span className="working-text">
            {voice.phase === "transcribing" ? "받아쓰는 중…" : "정리하는 중…"}
          </span>
        </p>
      )}
      {spoken && (
        <p className="m-0 flex items-center gap-2 px-1 text-[12px] text-meta">
          {spoken.showRaw ? "받아쓴 원문이에요" : "말버릇을 정리했어요"}
          <button
            type="button"
            className="rounded-md px-1.5 py-0.5 text-[12px] text-text-2 underline underline-offset-2 hover:bg-inset hover:text-ink"
            onMouseDown={(e) => e.preventDefault()}
            onClick={swapSpoken}
          >
            <span key={String(spoken.showRaw)} className="swap-in inline-block">
              {spoken.showRaw ? "정리본 보기" : "원문 보기"}
            </span>
          </button>
        </p>
      )}
      {(voice.error ?? voiceNote) && !voice.listening && (
        <p role="status" className="m-0 px-1 text-[12px] text-meta">
          {voice.error ?? voiceNote}
        </p>
      )}
      <ErrorText
        error={send.error ?? cancel.error ?? updateSpace.error ?? upload.error}
      />
      {(upload.isPending || upload.data) && (
        <p className="m-0 px-1 text-[12px] text-meta" aria-live="polite">
          {upload.isPending
            ? `파일 ${upload.variables?.length ?? ""}개를 자료로 올리는 중…`
            : `파일 ${upload.data?.length}개를 자료에 올렸어요. 색인이 끝나면 대화에서 찾아 쓸 수 있어요.`}
        </p>
      )}
      <div className="flex items-center gap-1.5">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
          <button
            type="button"
            aria-label="파일 첨부"
            title="파일을 자료로 올리기 (끌어다 놓아도 돼요)"
            disabled={upload.isPending}
            onClick={() => fileInput.current?.click()}
            className="inline-flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-full text-text-3 hover:bg-inset hover:text-ink disabled:opacity-50"
          >
            <PaperclipIcon />
          </button>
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
          <div className="max-w-[160px] min-w-0 shrink">
            <SelectMenu
              label="답할 봇"
              pill
              up
              value={bots.some((b) => b.id === botId) ? botId : AUTO}
              onChange={setBotId}
              options={[
                { value: AUTO, label: "Argos", hint: "모델 자동 선택" },
                ...bots.map((b) => ({
                  value: b.id,
                  label: b.display_name,
                  hint: `@${b.name}`,
                })),
              ]}
            />
          </div>
          <button
            type="button"
            onClick={cycleMode}
            disabled={updateSpace.isPending}
            className={`${pill} cursor-pointer border border-line-soft transition-colors hover:text-ink disabled:opacity-50`}
            aria-label={`도구 실행 권한: ${MODE_LABEL[currentMode]} (눌러서 전환)`}
            title="눌러서 도구 실행 권한 전환 (자동 편집 → 매번 묻기 → 전부 자동)"
          >
            <span key={currentMode} className="swap-in inline-block">
              {MODE_LABEL[currentMode]}
            </span>
          </button>
          {/* Private turns stay on this Mac or my network (LAN), never the cloud. */}
          {space.private && (
            <span className={pill} title="이 Mac이나 내 네트워크의 모델만 써요">
              비공개 · 클라우드 안 씀
            </span>
          )}
        </div>
        <button
          type="button"
          aria-label="음성으로 말하기"
          aria-pressed={voice.listening}
          aria-disabled={!voice.supported}
          title={
            !voice.supported
              ? "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요."
              : voice.local
                ? "눌러서 음성 받아쓰기 켜기/끄기 또는 ⌘E (이 Mac의 모델로 받아써요 · 소리 미저장)"
                : "눌러서 음성 받아쓰기 켜기/끄기 또는 ⌘E (소리 미저장)"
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
                "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요.",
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
            aria-label="중지"
            title="답 쓰기 멈추기"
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
            aria-label="보내기"
            title="보내기 (Enter, 줄바꿈은 Shift+Enter)"
            className={`${round} bg-cta text-on-cta`}
            disabled={!body.trim() || send.isPending}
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

/** The space's conversation: messages, streaming replies, tool steps and approvals. */
export function SpaceChat({
  space,
  placeholder = `#${space.name}에서 Argos에게 물어보거나 부탁해 보세요`,
  empty = "아직 대화가 없어요. 아래 입력창에 물어보거나 할 일을 적어 보세요.",
}: {
  space: Space;
  placeholder?: string;
  empty?: string;
}) {
  const { data: messages = [], isPending } = useMessages(space.id);
  const { data: runs = [] } = useRuns(space.id);
  const { data: approvals = [] } = useApprovals();
  const { data: providers } = useProviders();
  const { data: router } = useRouterConfig();
  const resend = useSendMessage(space.id);
  const end = useRef<HTMLDivElement>(null);
  const byId = new Map(runs.map((r) => [r.id, r]));
  const byMessage = new Map(runs.map((r) => [r.message_id, r]));
  const replied = new Set(messages.map((m) => m.run_id).filter(Boolean));
  const active = runs.find((r) => !replied.has(r.id) && ACTIVE.has(r.status));
  const noModel = providers !== undefined && !providers.some((p) => p.enabled);
  // Decision cards asked here, under the conversation (an active run shows its own).
  const decisions = approvals.filter(
    (a) =>
      a.action === "decision" &&
      (a.payload_json as DecisionPayload).space_id === space.id &&
      a.run_id !== active?.id,
  );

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
      pending: resend.isPending,
      onClick: () =>
        resend.mutate({
          body: question,
          pin: { provider_id: strong.provider_id, model_id: strong.model_id },
        }),
    };
  };

  // Follow the conversation as messages and runs arrive.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the counts are the trigger
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, runs.length]);

  return (
    <section aria-label="대화" className="flex grow flex-col gap-4">
      {noModel && (
        <div
          role="note"
          className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-2xl border border-line-soft bg-inset px-4 py-3 text-[13.5px]"
        >
          <span className="min-w-0 flex-1 text-balance break-keep text-text">
            아직 연결된 모델이 없어요. 모델을 하나 연결하면 바로 대화할 수
            있어요.
          </span>
          <Link to="/settings" className={`${btn.outline} forward-link h-8`}>
            모델 연결하기
            <span className="max-sm:hidden" aria-hidden="true">
              →
            </span>
          </Link>
        </div>
      )}
      {isPending ? (
        <Skeleton />
      ) : messages.length === 0 ? (
        <p className="content-in m-0 py-6 text-center text-[13.5px] text-meta">
          {empty}
        </p>
      ) : (
        <ol className="content-in m-0 flex list-none flex-col gap-5 p-0">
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
              <li key={message.id} className="flex flex-col gap-5">
                <p className="m-0 max-w-[80%] self-end rounded-2xl bg-inset px-4 py-2.5 text-[14px] whitespace-pre-wrap text-text select-text">
                  {message.body}
                </p>
                {run && !replied.has(run.id) && ACTIVE.has(run.status) && (
                  <PendingReply run={run} approvals={approvals} />
                )}
                {run &&
                  !replied.has(run.id) &&
                  (run.status === "error" || run.status === "cancelled") && (
                    <Failed
                      run={run}
                      escalate={
                        run.status === "error" ? escalateFor(run) : undefined
                      }
                    />
                  )}
              </li>
            );
          })}
        </ol>
      )}
      {decisions.length > 0 && (
        <div className="flex flex-col gap-2 py-2">
          {decisions.map((a) => (
            <ApprovalCard key={a.id} approval={a} />
          ))}
        </div>
      )}
      <div ref={end} />
      {/* Pinned to the bottom of the page's scroller, over the conversation. */}
      <div className="sticky bottom-0 z-10 -mx-2 mt-auto flex flex-col gap-1.5 bg-page px-2 pt-2 pb-4 max-md:pb-3">
        <ErrorText error={resend.error} />
        <Composer space={space} active={active} placeholder={placeholder} />
        {approvals.length > 0 && (
          <p className="m-0 px-2 text-[11.5px] text-meta">
            승인을 기다리는 요청 {approvals.length}개 ·{" "}
            <Link to="/approvals">승인 대기에서 보기</Link>
          </p>
        )}
      </div>
    </section>
  );
}
