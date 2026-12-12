import { createContext, useContext, useState } from "react";
import {
  type DraftComment,
  useCommentDraft,
  useDraft,
  useOpenDraft,
  useResolveDraftComment,
  useUpdateDraft,
} from "./api";
import { CloseIcon } from "./icons";
import { Markdown } from "./markdown";
import { btn, Chip, ErrorText } from "./ui";

/** Set by the space page: opens a draft beside the chat. Elsewhere (Today) there is no
 * side pane, so no "초안 열기" button either. */
export const DraftOpener = createContext<((draftId: string) => void) | null>(
  null,
);

const FENCE = /^\s*(```|~~~)/;

/** Paragraphs as the server splits them (drafts.paragraphs): blocks between blank
 * lines, a fenced code block staying whole. Comments point at these indexes. */
export function paragraphs(content: string): string[] {
  const blocks: string[] = [];
  let current: string[] = [];
  let fenced = false;
  const flush = () => {
    const block = current.join("\n").replace(/^\n+|\n+$/g, "");
    if (block.trim()) blocks.push(block);
    current = [];
  };
  for (const line of content.replace(/\r\n/g, "\n").split("\n")) {
    if (FENCE.test(line)) fenced = !fenced;
    if (!fenced && !line.trim()) flush();
    else current.push(line);
  }
  flush();
  return blocks;
}

const small = btn.outline.replace("h-9", "h-8").replace("px-4", "px-3");

/** "초안 열기": the draft of this reply or artifact (the same one every time), beside the
 * chat. */
export function OpenDraftButton({
  spaceId,
  title,
  sourceMessageId,
  sourceStepId,
  draftId,
}: {
  spaceId: string;
  title: string;
  sourceMessageId?: string;
  sourceStepId?: string;
  draftId?: string;
}) {
  const open = useContext(DraftOpener);
  const create = useOpenDraft();
  if (!open) return null;
  return (
    <div className="flex flex-col gap-1">
      <button
        type="button"
        className={`${btn.ghost.replace("h-9", "h-8")} self-start px-2 text-[12.5px]`}
        title="대화 옆에 초안을 나란히 열어요"
        disabled={create.isPending}
        onClick={() => {
          if (draftId) return open(draftId);
          create.mutate(
            {
              spaceId,
              title: title.slice(0, 200) || "초안",
              source_message_id: sourceMessageId,
              source_step_id: sourceStepId,
            },
            { onSuccess: (draft) => open(draft.id) },
          );
        }}
      >
        초안 열기 · 나란히 보기
      </button>
      <ErrorText error={create.error} />
    </div>
  );
}

/** One open comment: waiting for the agent's proposal, or the proposal as a
 * before/after diff to apply (on the revision shown) or throw away. */
function CommentCard({
  draftId,
  revision,
  before,
  comment,
}: {
  draftId: string;
  revision: number;
  before: string;
  comment: DraftComment;
}) {
  const resolve = useResolveDraftComment();
  const act = (status: "applied" | "dismissed") =>
    resolve.mutate({
      id: draftId,
      commentId: comment.id,
      status,
      expected_revision: status === "applied" ? revision : undefined,
    });
  return (
    <div className="flex flex-col gap-2 rounded-2xl border border-line-soft bg-page p-3 text-[13px]">
      <p className="m-0 text-text-2">
        <span className="text-meta">요청 · </span>
        {comment.body || "수정 제안"}
      </p>
      {comment.proposed_text ? (
        <div className="flex flex-col gap-1.5" data-testid="draft-diff">
          <del className="rounded-lg bg-danger-bg px-3 py-2 whitespace-pre-wrap text-danger">
            {before}
          </del>
          <ins className="rounded-lg border-l-2 border-cta bg-inset px-3 py-2 whitespace-pre-wrap text-text no-underline">
            {comment.proposed_text}
          </ins>
        </div>
      ) : (
        <p className="m-0 text-meta" aria-live="polite">
          대화에서 수정안을 기다리는 중…
        </p>
      )}
      <div className="flex gap-2">
        {comment.proposed_text && (
          <button
            type="button"
            className={btn.cta
              .replace("h-9", "h-8")
              .replace("px-[18px]", "px-3")}
            disabled={resolve.isPending}
            onClick={() => act("applied")}
          >
            적용
          </button>
        )}
        <button
          type="button"
          className={small}
          disabled={resolve.isPending}
          onClick={() => act("dismissed")}
        >
          버리기
        </button>
      </div>
      <ErrorText error={resolve.error} />
    </div>
  );
}

/** The draft beside the chat: paragraphs to comment on (a comment asks the chat for a
 * replacement), proposals to apply, and plain editing. Every write names the revision
 * it was made on; a stale one is refused (409) and the latest is shown instead. */
export function DraftPanel({
  draftId,
  onClose,
}: {
  draftId: string;
  onClose: () => void;
}) {
  const { data: draft, error, isPending } = useDraft(draftId);
  const comment = useCommentDraft();
  const update = useUpdateDraft();
  const [selected, setSelected] = useState<number | null>(null);
  const [note, setNote] = useState("");
  // Editing keeps the revision it started from: a draft changed meanwhile is refused.
  const [editing, setEditing] = useState<{ base: number; text: string }>();

  if (!draft)
    return (
      <section aria-label="초안" className="flex flex-col gap-3 p-1">
        <div className="flex justify-end">
          <button
            type="button"
            aria-label="초안 닫기"
            className={btn.icon}
            onClick={onClose}
          >
            <CloseIcon />
          </button>
        </div>
        {isPending ? (
          <p className="m-0 text-[13px] text-meta">불러오는 중…</p>
        ) : (
          <ErrorText error={error} />
        )}
      </section>
    );

  const blocks = paragraphs(draft.content);
  const open = (draft.comments ?? []).filter((c) => c.status === "open");
  const send = (index: number) => {
    if (!note.trim()) return;
    comment.mutate(
      {
        id: draft.id,
        revision: draft.revision,
        paragraph_index: index,
        body: note.trim(),
      },
      {
        onSuccess: () => {
          setNote("");
          setSelected(null);
        },
      },
    );
  };
  const save = () => {
    if (!editing) return;
    update.mutate(
      { id: draft.id, expected_revision: editing.base, content: editing.text },
      { onSuccess: () => setEditing(undefined) },
    );
  };

  return (
    <section aria-label="초안" className="flex flex-col gap-4">
      <header className="flex items-center gap-2">
        <h2 className="m-0 min-w-0 flex-1 truncate text-[17px] font-medium text-ink">
          {draft.title}
        </h2>
        <Chip>{draft.revision}판</Chip>
        {!editing && (
          <button
            type="button"
            className={small}
            onClick={() => {
              update.reset();
              setEditing({ base: draft.revision, text: draft.content });
            }}
          >
            직접 고치기
          </button>
        )}
        <button
          type="button"
          aria-label="초안 닫기"
          className={btn.icon}
          onClick={onClose}
        >
          <CloseIcon />
        </button>
      </header>

      {editing ? (
        <div className="flex flex-col gap-2">
          <textarea
            aria-label="초안 내용"
            className="min-h-[50vh] w-full resize-y rounded-2xl border border-line bg-card p-3 font-mono text-[13px] text-text outline-none focus:border-ink"
            value={editing.text}
            onChange={(e) => setEditing({ ...editing, text: e.target.value })}
          />
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className={btn.cta.replace("h-9", "h-8")}
              disabled={update.isPending || editing.text === draft.content}
              onClick={save}
            >
              저장
            </button>
            <button
              type="button"
              className={small}
              onClick={() => setEditing(undefined)}
            >
              취소
            </button>
            {editing.base !== draft.revision && (
              <button
                type="button"
                className={btn.ghost.replace("h-9", "h-8")}
                onClick={() => {
                  update.reset();
                  setEditing({ base: draft.revision, text: draft.content });
                }}
              >
                최신 내용으로 다시 고치기
              </button>
            )}
          </div>
          <ErrorText error={update.error} />
        </div>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-1 p-0">
          {blocks.length === 0 && (
            <li className="text-[13px] text-meta">
              빈 초안이에요. 직접 고치기로 내용을 적어 보세요.
            </li>
          )}
          {blocks.map((block, index) => {
            const mine = open.filter((c) => c.paragraph_index === index);
            const active = selected === index;
            return (
              // biome-ignore lint/suspicious/noArrayIndexKey: paragraphs are positional (comments point at indexes)
              <li key={index} className="flex flex-col gap-2">
                <div
                  className={`relative rounded-xl px-3 py-1.5 transition-colors ${
                    active || mine.length ? "bg-inset" : "hover:bg-inset"
                  }`}
                >
                  <Markdown text={block} />
                  <button
                    type="button"
                    aria-label={`${index + 1}번째 문단에 수정 요청`}
                    aria-pressed={active}
                    className="absolute inset-0 cursor-pointer rounded-xl"
                    onClick={() => {
                      comment.reset();
                      setSelected(active ? null : index);
                    }}
                  />
                </div>
                {active && (
                  <div className="flex flex-col gap-2 px-3">
                    <textarea
                      // biome-ignore lint/a11y/noAutofocus: opened by the click that asks for it
                      autoFocus
                      aria-label="수정 요청"
                      placeholder="어떻게 고칠까요? 예: 더 짧게, 근거 하나 더"
                      className="min-h-16 w-full resize-y rounded-xl border border-line bg-card p-2.5 text-[13.5px] text-text outline-none placeholder:text-meta focus:border-ink"
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && (e.metaKey || e.ctrlKey))
                          send(index);
                      }}
                    />
                    <div className="flex gap-2">
                      <button
                        type="button"
                        className={btn.cta.replace("h-9", "h-8")}
                        disabled={comment.isPending || !note.trim()}
                        onClick={() => send(index)}
                      >
                        대화로 수정 요청
                      </button>
                      <button
                        type="button"
                        className={small}
                        onClick={() => setSelected(null)}
                      >
                        취소
                      </button>
                    </div>
                    <ErrorText error={comment.error} />
                  </div>
                )}
                {mine.map((c) => (
                  <div key={c.id} className="px-3">
                    <CommentCard
                      draftId={draft.id}
                      revision={draft.revision}
                      before={block}
                      comment={c}
                    />
                  </div>
                ))}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
