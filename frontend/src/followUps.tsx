import { type FormEvent, useRef, useState } from "react";
import { type FollowUp, useSpaces, useUpdateFollowUp } from "./api";
import { t } from "./i18n";
import { useAnswerInComposer } from "./tray";
import { btn, Chip, ErrorText, field } from "./ui";
import { formatWhen } from "./when";

const STATUS: Record<FollowUp["status"], string> = {
  scheduled: t("예정", "Scheduled"),
  snoozed: t("미룸", "Postponed"),
  asked: t("답 기다림", "Waiting for an answer"),
  answered: t("답함", "Answered"),
  dismissed: t("그만 받음", "Stopped"),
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
  const answerInComposer = useAnswerInComposer();
  const write = async (body: {
    status: "answered" | "snoozed" | "dismissed";
    answer?: string;
  }) => {
    if (sent.current) return;
    sent.current = true;
    try {
      await update.mutateAsync({ id: followUp.id, ...body });
    } finally {
      sent.current = false;
    }
  };
  // Buttons show the error on the card (update.error).
  const act = (body: Parameters<typeof write>[0]) =>
    void write(body).catch(() => {});
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (answer.trim()) act({ status: "answered", answer: answer.trim() });
  };
  return (
    <section
      aria-label={t(
        `후속 질문: ${followUp.prompt}`,
        `Follow-up: ${followUp.prompt}`,
      )}
      className="flex flex-col gap-1.5"
    >
      <div className="flex min-h-5 flex-wrap items-center gap-2 pr-36 text-[12px] text-meta">
        <span className="font-medium text-text-2">
          {t("후속 질문", "Follow-up")}
        </span>
        {space && <span>#{space.name}</span>}
        <span className="tabular-nums">{formatWhen(followUp.due_at)}</span>
        {followUp.status !== "asked" && <Chip>{STATUS[followUp.status]}</Chip>}
      </div>
      <p className="m-0 text-[15px] font-medium break-keep text-ink">
        {followUp.prompt}
      </p>
      {answering ? (
        <form onSubmit={submit} className="flex items-center gap-2">
          <input
            aria-label={t("후속 질문에 답하기", "Answer the follow-up")}
            placeholder={t(
              "답을 적으면 그 스페이스의 대화로 이어져요",
              "Your answer continues in that space's chat",
            )}
            className={field}
            value={answer}
            // biome-ignore lint/a11y/noAutofocus: opened by the user's click
            autoFocus
            onChange={(e) => setAnswer(e.target.value)}
          />
          <button
            type="submit"
            className={btn.cta}
            disabled={busy || !answer.trim()}
          >
            {t("보내기", "Send")}
          </button>
        </form>
      ) : (
        <div className="mt-1.5 flex flex-wrap gap-1">
          <button
            type="button"
            className={btn.outline}
            onClick={() =>
              answerInComposer
                ? answerInComposer({
                    id: followUp.id,
                    to: followUp.prompt,
                    send: (text) => write({ status: "answered", answer: text }),
                  })
                : setAnswering(true)
            }
          >
            {followUp.status === "asked"
              ? t("답하기", "Answer")
              : t("지금 답하기", "Answer now")}
          </button>
          <button
            type="button"
            className={btn.ghost}
            disabled={busy}
            onClick={() => act({ status: "snoozed" })}
          >
            {t("내일로 미루기", "Ask tomorrow")}
          </button>
          <button
            type="button"
            className={btn.ghost}
            disabled={busy}
            onClick={() => act({ status: "dismissed" })}
          >
            {t("그만 받기", "Stop asking")}
          </button>
        </div>
      )}
      <ErrorText error={update.error} />
    </section>
  );
}
