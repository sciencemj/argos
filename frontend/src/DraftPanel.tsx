import { createContext, useContext, useState } from "react";
import {
  type DraftComment,
  type DraftDetail,
  useBots,
  useCommentDraft,
  useDraft,
  useHandoffDraft,
  useOpenDraft,
  useProviders,
  useResolveDraftComment,
  useSpaces,
  useUpdateDraft,
} from "./api";
import { t } from "./i18n";
import { CloseIcon } from "./icons";
import { Markdown } from "./markdown";
import { btn, Chip, ErrorText, localityLabel, SelectMenu } from "./ui";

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
        className={`${btn.ghost.replace("h-9", "h-8")} self-start px-2 text-[12px]`}
        title={t(
          "대화 옆에 초안을 나란히 열어요",
          "Opens the draft beside the conversation",
        )}
        disabled={create.isPending}
        onClick={() => {
          if (draftId) return open(draftId);
          create.mutate(
            {
              spaceId,
              title: title.slice(0, 200) || t("초안", "Draft"),
              source_message_id: sourceMessageId,
              source_step_id: sourceStepId,
            },
            { onSuccess: (draft) => open(draft.id) },
          );
        }}
      >
        {t("초안 열기 · 나란히 보기", "Open draft side by side")}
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
    <div className="flex flex-col gap-2 rounded-2xl border border-line-soft bg-page p-3 text-[13.5px]">
      <p className="m-0 text-text-2">
        <span className="text-meta">{t("요청 · ", "Request · ")}</span>
        {comment.body || t("수정 제안", "Suggested edit")}
      </p>
      {comment.proposed_text ? (
        <div className="flex flex-col gap-1.5" data-testid="draft-diff">
          <del className="rounded-lg bg-danger-bg px-3 py-2 whitespace-pre-wrap text-danger">
            {before}
          </del>
          <ins className="rounded-lg border-l-2 border-step-4 bg-inset px-3 py-2 whitespace-pre-wrap text-text no-underline">
            {comment.proposed_text}
          </ins>
        </div>
      ) : (
        <p className="m-0 text-meta" aria-live="polite">
          {t(
            "대화에서 수정안을 기다리는 중…",
            "Waiting for a suggested edit from the conversation…",
          )}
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
            {t("적용", "Apply")}
          </button>
        )}
        <button
          type="button"
          className={small}
          disabled={resolve.isPending}
          onClick={() => act("dismissed")}
        >
          {t("버리기", "Discard")}
        </button>
      </div>
      <ErrorText error={resolve.error} />
    </div>
  );
}

/** 다른 봇에 검토 맡기기: what goes out (title, revision, the request), to which bot.
 * In a private space only bots on this Mac or the user's network are offered (the
 * server checks again). On success the review turn streams in the chat beside. */
function HandoffDialog({
  draft,
  onClose,
}: {
  draft: DraftDetail;
  onClose: () => void;
}) {
  const { data: bots = [] } = useBots();
  const { data: providers = [] } = useProviders();
  const { data: spaces = [] } = useSpaces();
  const handoff = useHandoffDraft();
  const [botId, setBotId] = useState<string>();
  const [instruction, setInstruction] = useState("");
  const isPrivate = spaces.find((s) => s.id === draft.space_id)?.private;
  const options = bots.flatMap((bot) => {
    const provider = providers.find((p) => p.id === bot.provider_id);
    if (isPrivate && provider?.locality === "cloud") return [];
    const hint = provider
      ? `${provider.name} · ${localityLabel(provider.locality)}`
      : t("라우터가 고름", "The router chooses");
    return [
      { value: bot.id, label: `@${bot.name} · ${bot.display_name}`, hint },
    ];
  });
  const send = () => {
    if (!botId || !instruction.trim()) return;
    handoff.mutate(
      { id: draft.id, bot_id: botId, instruction: instruction.trim() },
      { onSuccess: onClose },
    );
  };
  return (
    <section
      aria-label={t("검토 봇에 보내기", "Send for review")}
      className="flex flex-col gap-3 rounded-2xl border border-line bg-page p-4 text-[13.5px]"
    >
      <p className="m-0 text-text-2">
        <span className="text-meta">{t("전달 내용 · ", "Sending · ")}</span>
        {t(
          `${draft.title} · ${draft.revision}판 전체`,
          `${draft.title} · all of version ${draft.revision}`,
        )}
      </p>
      {isPrivate && (
        <p role="note" className="m-0 text-[12px] text-warn">
          {t(
            "비공개 스페이스 — 로컬 봇만 선택 가능",
            "Private space: only local bots can be chosen",
          )}
        </p>
      )}
      {options.length === 0 ? (
        <p className="m-0 text-meta">
          {t(
            "보낼 수 있는 봇이 없어요. 설정에서 봇을 만들어 주세요.",
            "There's no bot to send it to. Add one under Bots in the sidebar.",
          )}
        </p>
      ) : (
        <SelectMenu
          label={t("검토할 봇", "Reviewing bot")}
          placeholder={t("봇 선택", "Choose a bot")}
          value={botId}
          options={options}
          onChange={setBotId}
        />
      )}
      <textarea
        aria-label={t("검토 요청", "Review request")}
        placeholder={t(
          "예: 논리 허점과 근거만 검토해 줘",
          "e.g. Only check the logic and the evidence",
        )}
        className="min-h-16 w-full resize-y rounded-xl border border-line bg-card p-2.5 text-[13.5px] text-text outline-none placeholder:text-meta focus:border-ink"
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
      />
      <div className="flex gap-2">
        <button
          type="button"
          className={btn.cta.replace("h-9", "h-8")}
          disabled={handoff.isPending || !botId || !instruction.trim()}
          onClick={send}
        >
          {t("보내기", "Send")}
        </button>
        <button type="button" className={small} onClick={onClose}>
          {t("취소", "Cancel")}
        </button>
      </div>
      <ErrorText error={handoff.error} />
    </section>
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
  const [handingOff, setHandingOff] = useState(false);

  if (!draft)
    return (
      <section
        aria-label={t("초안", "Draft")}
        className="flex flex-col gap-3 p-1"
      >
        <div className="flex justify-end">
          <button
            type="button"
            aria-label={t("초안 닫기", "Close draft")}
            className={btn.icon}
            onClick={onClose}
          >
            <CloseIcon />
          </button>
        </div>
        {isPending ? (
          <p className="m-0 text-[13.5px] text-meta">
            {t("불러오는 중…", "Loading…")}
          </p>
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
    <section aria-label={t("초안", "Draft")} className="flex flex-col gap-4">
      <header className="flex items-center gap-2">
        <h2 className="m-0 min-w-0 flex-1 truncate text-[20px] font-medium text-ink">
          {draft.title}
        </h2>
        <Chip>{t(`${draft.revision}판`, `v${draft.revision}`)}</Chip>
        {!editing && (
          <button
            type="button"
            className={small}
            aria-expanded={handingOff}
            onClick={() => setHandingOff(!handingOff)}
          >
            {t("검토 봇에 보내기", "Send for review")}
          </button>
        )}
        {!editing && (
          <button
            type="button"
            className={small}
            onClick={() => {
              update.reset();
              setEditing({ base: draft.revision, text: draft.content });
            }}
          >
            {t("직접 고치기", "Edit")}
          </button>
        )}
        <button
          type="button"
          aria-label={t("초안 닫기", "Close draft")}
          className={btn.icon}
          onClick={onClose}
        >
          <CloseIcon />
        </button>
      </header>
      {handingOff && !editing && (
        <HandoffDialog draft={draft} onClose={() => setHandingOff(false)} />
      )}

      {editing ? (
        <div className="flex flex-col gap-2">
          <textarea
            aria-label={t("초안 내용", "Draft text")}
            className="min-h-[50vh] w-full resize-y rounded-2xl border border-line bg-card p-3 font-mono text-[13.5px] text-text outline-none focus:border-ink"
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
              {t("저장", "Save")}
            </button>
            <button
              type="button"
              className={small}
              onClick={() => setEditing(undefined)}
            >
              {t("취소", "Cancel")}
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
                {t(
                  "최신 내용으로 다시 고치기",
                  "Start over from the latest version",
                )}
              </button>
            )}
          </div>
          <ErrorText error={update.error} />
        </div>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-1 p-0">
          {blocks.length === 0 && (
            <li className="text-[13.5px] text-meta">
              {t(
                "빈 초안이에요. 직접 고치기로 내용을 적어 보세요.",
                "This draft is empty. Choose Edit to write something.",
              )}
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
                    aria-label={t(
                      `${index + 1}번째 문단에 수정 요청`,
                      `Request a change to paragraph ${index + 1}`,
                    )}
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
                      aria-label={t("수정 요청", "Requested change")}
                      placeholder={t(
                        "어떻게 고칠까요? 예: 더 짧게, 근거 하나 더",
                        "What should change? e.g. shorter, one more source",
                      )}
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
                        {t("대화로 수정 요청", "Ask in the conversation")}
                      </button>
                      <button
                        type="button"
                        className={small}
                        onClick={() => setSelected(null)}
                      >
                        {t("취소", "Cancel")}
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
