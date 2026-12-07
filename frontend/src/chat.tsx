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
  useResolveApproval,
  useRuns,
  useSendMessage,
  useUpdateSpace,
} from "./api";
import { type ArtifactKind, ArtifactView } from "./artifact";
import { ArrowUpIcon, StopIcon } from "./icons";
import { btn, Chip, card, ErrorText, localityLabel, SelectMenu } from "./ui";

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
  source?: string;
  locality?: string;
  provider_name?: string;
  model_id?: string;
  reason?: string;
  downgraded?: boolean;
};

/** "Tev1 → 이 기기": who routed the turn and where it ran. */
export function RouterBadge({ run }: { run: Run }) {
  const d = (run.router_decision_json ?? {}) as Decision;
  const who = ADAPTER_LABEL[d.adapter ?? ""] ?? d.adapter ?? "라우터";
  const fallback = d.source === "fallback" ? " (대체)" : "";
  const title = [d.provider_name, d.model_id, d.reason]
    .filter(Boolean)
    .join(" · ");
  return (
    <span className="flex flex-wrap items-center gap-1.5" title={title}>
      <span
        className={`rounded-full bg-inset px-[9px] py-0.5 text-[11.5px] font-medium whitespace-nowrap ${
          d.locality === "cloud" ? "text-warn" : "text-text-2"
        }`}
      >
        {who}
        {fallback} → {localityLabel(d.locality ?? "")}
      </span>
      {d.downgraded && <Chip>예산 한도로 로컬</Chip>}
      <span className="font-mono text-[11.5px] text-meta">{d.model_id}</span>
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
  return (
    <>
      {spaceId &&
        artifacts.map((step) => {
          const args = step.args_json as ArtifactArgs;
          return (
            <ArtifactView
              key={step.id}
              stepId={step.id}
              spaceId={spaceId}
              title={String(args.title ?? "아티팩트")}
              kind={args.kind as ArtifactKind}
              code={args.code as string}
              initialState={args.state}
            />
          );
        })}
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
                <code className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-meta">
                  {JSON.stringify(step.args_json)}
                </code>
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

export function ApprovalCard({ approval }: { approval: Approval }) {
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
    <div className="flex flex-col gap-2 rounded-2xl bg-inset p-3">
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <span className="font-medium text-danger">승인 대기</span>
        <span className="text-ink">{toolLabel(payload.tool)}</span>
        {who && <Chip>{who} 요청</Chip>}
      </div>
      {payload.title ? (
        <p className="m-0 text-[13.5px] text-text">{payload.title}</p>
      ) : (
        <code className="font-mono text-[11.5px] break-all text-text-2">
          {JSON.stringify(payload.args)}
        </code>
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
        <p className="m-0 text-[14px] whitespace-pre-wrap text-text select-text">
          {text}
        </p>
      ) : (
        <p className="m-0 text-[13px] text-meta" aria-live="polite">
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

function Reply({ message, run }: { message: ChatMessage; run?: Run }) {
  return (
    <div className="flex flex-col gap-2">
      {run && <RouterBadge run={run} />}
      <p className="m-0 text-[14px] whitespace-pre-wrap text-text select-text">
        {message.body}
      </p>
      {run && <Steps steps={run.steps ?? []} spaceId={run.space_id} />}
    </div>
  );
}

function Failed({ run }: { run: Run }) {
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
    </div>
  );
}

const AUTO = "auto";
const pill =
  "inline-flex h-8 shrink-0 items-center rounded-full bg-inset px-3 text-[12px] font-medium whitespace-nowrap text-text-2";

/** The chat composer: an elevated card with a growing textarea and a bottom bar (who
 * answers and how on the left; send, or stop while a reply is being written, on the right). */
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
  const { data: bots = [] } = useBots();
  const [params] = useSearchParams();
  // ?bot=<id> (from the command bar) starts with that bot.
  const [botId, setBotId] = useState(params.get("bot") ?? AUTO);
  const [body, setBody] = useState("");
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
      { onSuccess: () => setBody("") },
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
      className={`${card} flex flex-col gap-2 px-4 pt-3.5 pb-2.5 shadow-lift transition-[border-color,box-shadow] focus-within:border-step-3 focus-within:ring-[3px] focus-within:ring-cta/25`}
    >
      <textarea
        aria-label="메시지"
        rows={Math.min(8, Math.max(2, body.split("\n").length))}
        value={body}
        onChange={(e) => setBody(e.target.value)}
        onKeyDown={onKey}
        placeholder={placeholder}
        className="block w-full resize-none border-0 bg-transparent px-1 text-[15px] leading-[1.6] text-text outline-none select-text placeholder:text-meta focus-visible:outline-none"
      />
      <ErrorText error={send.error ?? cancel.error ?? updateSpace.error} />
      <div className="flex items-center gap-1.5">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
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
            {MODE_LABEL[currentMode]}
          </button>
          {/* Private turns stay on this Mac or my network (LAN), never the cloud. */}
          {space.private && (
            <span className={pill} title="이 Mac이나 내 네트워크의 모델만 써요">
              비공개 · 클라우드 안 씀
            </span>
          )}
        </div>
        <span className="shrink-0 text-[11.5px] text-meta max-md:hidden">
          Shift+Enter 줄바꿈
        </span>
        {stopping ? (
          <button
            type="button"
            aria-label="중지"
            title="답 쓰기 멈추기"
            className={`${round} bg-step-5 text-on-dark`}
            disabled={cancel.isPending}
            onClick={() => cancel.mutate(active.id)}
          >
            <StopIcon />
          </button>
        ) : (
          <button
            type="submit"
            aria-label="보내기"
            title="보내기 (Enter)"
            className={`${round} bg-cta text-on-cta`}
            disabled={!body.trim() || send.isPending}
          >
            <ArrowUpIcon size={17} />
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
  const end = useRef<HTMLDivElement>(null);
  const byId = new Map(runs.map((r) => [r.id, r]));
  const byMessage = new Map(runs.map((r) => [r.message_id, r]));
  const replied = new Set(messages.map((m) => m.run_id).filter(Boolean));
  const active = runs.find((r) => !replied.has(r.id) && ACTIVE.has(r.status));

  // Follow the conversation as messages and runs arrive.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the counts are the trigger
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, runs.length]);

  return (
    <section aria-label="대화" className="flex grow flex-col gap-4">
      {messages.length === 0 ? (
        <p className="m-0 py-6 text-center text-[13.5px] text-meta">
          {isPending ? "불러오는 중…" : empty}
        </p>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-5 p-0">
          {messages.map((message) => {
            if (message.role === "assistant")
              return (
                <li key={message.id}>
                  <Reply
                    message={message}
                    run={byId.get(message.run_id ?? "")}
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
                    <Failed run={run} />
                  )}
              </li>
            );
          })}
        </ol>
      )}
      <div ref={end} />
      {/* Pinned to the bottom of the page's scroller, over the conversation. */}
      <div className="sticky bottom-0 z-10 -mx-2 mt-auto flex flex-col gap-1.5 bg-page px-2 pt-2 pb-4 max-md:pb-3">
        <Composer space={space} active={active} placeholder={placeholder} />
        <p className="m-0 px-2 text-[11.5px] text-meta">
          승인이 필요한 요청은 <Link to="/approvals">승인 대기</Link>에도
          모여요.
        </p>
      </div>
    </section>
  );
}
