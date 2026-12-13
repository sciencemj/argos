import { type FormEvent, useRef, useState } from "react";
import { type FollowUp, useSpaces, useUpdateFollowUp } from "./api";
import { btn, Chip, ErrorText, formatTime } from "./ui";

const small = (base: string) =>
  base.replace("h-9", "h-8").replace("text-[13.5px]", "text-[12.5px]");

const STATUS: Record<FollowUp["status"], string> = {
  scheduled: "예정",
  snoozed: "미룸",
  asked: "답 기다림",
  answered: "답함",
  dismissed: "그만 받음",
};

/** A promised question: 답하기 posts the answer in its space (Argos carries on there),
 * 내일로 미루기 asks again a day later, 그만 받기 never asks. */
export function FollowUpCard({ followUp }: { followUp: FollowUp }) {
  const update = useUpdateFollowUp();
  const { data: spaces = [] } = useSpaces();
  const [answering, setAnswering] = useState(false);
  const [answer, setAnswer] = useState("");
  const sent = useRef(false); // one answer even on a fast double click
  const space = spaces.find((s) => s.id === followUp.space_id);
  const busy = update.isPending;
  const act = (body: {
    status: "answered" | "snoozed" | "dismissed";
    answer?: string;
  }) => {
    if (sent.current) return;
    sent.current = true;
    update.mutate(
      { id: followUp.id, ...body },
      { onSettled: () => (sent.current = false) },
    );
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (answer.trim()) act({ status: "answered", answer: answer.trim() });
  };
  return (
    <section
      aria-label={`후속 질문: ${followUp.prompt}`}
      className="lift-card flex flex-col gap-2 rounded-2xl bg-inset p-3"
    >
      <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
        <span className="font-medium text-cta">후속 질문</span>
        {space && <span className="text-text-3">#{space.name}</span>}
        <span className="font-mono text-[11.5px] text-meta">
          {formatTime(followUp.due_at)}
        </span>
        {followUp.status !== "asked" && <Chip>{STATUS[followUp.status]}</Chip>}
      </div>
      <p className="m-0 text-[14px] text-ink">{followUp.prompt}</p>
      {answering ? (
        <form onSubmit={submit} className="flex items-center gap-2">
          <input
            aria-label="후속 질문에 답하기"
            placeholder="답을 적으면 그 영역 대화로 이어져요"
            className="h-8 min-w-0 flex-1 rounded-full border border-line bg-card px-3 text-[13px] text-text outline-none focus:border-ink"
            value={answer}
            // biome-ignore lint/a11y/noAutofocus: opened by the user's click
            autoFocus
            onChange={(e) => setAnswer(e.target.value)}
          />
          <button
            type="submit"
            className={small(btn.cta)}
            disabled={busy || !answer.trim()}
          >
            보내기
          </button>
        </form>
      ) : (
        <div className="flex flex-wrap gap-1">
          <button
            type="button"
            className={small(btn.outline)}
            onClick={() => setAnswering(true)}
          >
            {followUp.status === "asked" ? "답하기" : "지금 답하기"}
          </button>
          <button
            type="button"
            className={small(btn.ghost)}
            disabled={busy}
            onClick={() => act({ status: "snoozed" })}
          >
            내일로 미루기
          </button>
          <button
            type="button"
            className={small(btn.ghost)}
            disabled={busy}
            onClick={() => act({ status: "dismissed" })}
          >
            그만 받기
          </button>
        </div>
      )}
      <ErrorText error={update.error} />
    </section>
  );
}
