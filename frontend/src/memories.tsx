import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { type Memory, useSpaces, useUpdateMemory } from "./api";
import { btn, Chip, ConfirmDialog, ErrorText, field, formatTime } from "./ui";

const inline = field.replace("w-full ", "");
// The row's buttons, a size down from btn's.
const smallCta = btn.cta
  .replace("h-9", "h-7")
  .replace("px-[18px]", "px-3")
  .replace("text-[13.5px]", "text-[12px]");
const smallGhost = btn.ghost
  .replace("h-9", "h-7")
  .replace("text-[13.5px]", "text-[12px]");

export const isExpired = (m: Memory) =>
  m.expires_at !== null && new Date(m.expires_at) <= new Date();

/** Where a memory came from: a link to its conversation with the message as a preview. */
function Source({ memory }: { memory: Memory }) {
  const { data: spaces = [] } = useSpaces();
  const [open, setOpen] = useState(false);
  const source = memory.source;
  if (!source)
    return (
      <span className="text-[12px] text-meta">
        {memory.source_message_id ? "출처 메시지가 지워졌어요" : "출처 미지정"}
      </span>
    );
  const today = spaces.find((s) => s.kind === "system")?.id;
  const to =
    (source.space_id === today ? "/today" : `/s/${source.space_id}`) +
    `?m=${source.message_id}`;
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        className="cursor-pointer border-0 bg-transparent p-0 text-[12px] text-text-3 underline-offset-2 hover:text-ink hover:underline"
        onClick={() => setOpen(!open)}
      >
        출처 · {source.space_name ?? "지워진 영역"}
      </button>
      {open && (
        <blockquote className="m-0 w-full rounded-xl bg-inset px-3 py-2 text-[12px] text-text-2">
          <span className="select-text whitespace-pre-wrap">
            {source.snippet}
          </span>
          <Link
            to={to}
            className="forward-link mt-1 block text-[12px] text-text-3 hover:text-ink"
          >
            대화 열기
            <span className="inline-block" aria-hidden="true">
              →
            </span>
          </Link>
        </blockquote>
      )}
    </>
  );
}

/** One memory: source, status and expiry, with 확인·거절, 정정 and 사용 중지. */
export function MemoryRow({
  memory,
  extra,
}: {
  memory: Memory;
  extra?: ReactNode;
}) {
  const update = useUpdateMemory();
  const [editing, setEditing] = useState(false);
  const [content, setContent] = useState(memory.content);
  const [retracting, setRetracting] = useState(false);
  const set = (body: Partial<Pick<Memory, "content" | "status">>) =>
    update.mutate({ id: memory.id, ...body });
  const save = () => {
    setEditing(false);
    if (content.trim() && content.trim() !== memory.content)
      set({ content: content.trim() });
    else setContent(memory.content);
  };
  const pending = memory.status === "pending";
  const retracted = memory.status === "retracted";
  const expired = isExpired(memory);
  return (
    <li className="flex flex-col gap-1 border-b border-line-soft py-2 text-[13.5px] last:border-b-0">
      <div className="flex min-h-8 flex-wrap items-center gap-2">
        {editing ? (
          <input
            aria-label="기억 정정"
            className={`${inline} h-8 min-w-0 flex-1`}
            value={content}
            // biome-ignore lint/a11y/noAutofocus: editing starts on the user's click
            autoFocus
            onChange={(e) => setContent(e.target.value)}
            onBlur={save}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return;
              if (e.key === "Enter") save();
              if (e.key === "Escape") {
                setContent(memory.content);
                setEditing(false);
              }
            }}
          />
        ) : (
          <span
            className={`min-w-0 flex-1 select-text ${
              retracted || expired ? "text-meta line-through" : "text-text"
            }`}
          >
            {memory.content}
          </span>
        )}
        {pending && <Chip>확인 대기</Chip>}
        {retracted && <Chip>사용 중지</Chip>}
        {memory.expires_at && (
          <span
            className={`tabular-nums text-[12px] whitespace-nowrap ${
              expired
                ? "rounded-full bg-danger-bg px-1.5 text-danger"
                : "text-meta"
            }`}
          >
            {expired ? "만료 · " : ""}
            {formatTime(memory.expires_at)}
            {expired ? "" : "까지"}
          </span>
        )}
        {extra}
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Source memory={memory} />
        <span className="tabular-nums text-[12px] text-meta">
          {formatTime(memory.created_at)}
        </span>
        <span className="flex-1" />
        {pending ? (
          <>
            <button
              type="button"
              className={smallCta}
              aria-label={`${memory.content} 확인`}
              disabled={update.isPending}
              onClick={() => set({ status: "active" })}
            >
              확인
            </button>
            <button
              type="button"
              className={smallGhost}
              aria-label={`${memory.content} 거절`}
              disabled={update.isPending}
              onClick={() => set({ status: "retracted" })}
            >
              거절
            </button>
          </>
        ) : retracted ? (
          <button
            type="button"
            className={smallGhost}
            disabled={update.isPending}
            onClick={() => set({ status: "active" })}
          >
            다시 사용
          </button>
        ) : (
          <>
            <button
              type="button"
              className={smallGhost}
              aria-label={`${memory.content} 정정`}
              onClick={() => setEditing(true)}
            >
              수정
            </button>
            <button
              type="button"
              className={smallGhost}
              aria-label={`${memory.content} 사용 중지`}
              onClick={() => setRetracting(true)}
            >
              사용 중지
            </button>
          </>
        )}
      </div>
      <ErrorText error={update.error} />
      <ConfirmDialog
        open={retracting}
        title="이 기억을 그만 쓸까요?"
        message="사용 중지한 기억은 앞으로 검색, 에이전트 대화, 오늘 요약과 제안에 쓰이지 않아요. 바뀐 기록은 활동 기록에 따로 남고, 언제든 다시 쓸 수 있어요."
        confirm="사용 중지"
        onConfirm={() => {
          setRetracting(false);
          set({ status: "retracted" });
        }}
        onClose={() => setRetracting(false)}
      />
    </li>
  );
}
