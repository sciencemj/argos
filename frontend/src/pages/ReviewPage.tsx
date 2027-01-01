import { type FormEvent, type ReactNode, useState } from "react";
import {
  type Approval,
  useCreateFollowUp,
  useFollowUps,
  useSpaces,
  useSummarizeWeek,
  useWeeklyReview,
} from "../api";
import { FollowUpCard } from "../followUps";
import { locale, t } from "../i18n";
import {
  btn,
  card,
  Empty,
  ErrorText,
  field,
  formatTime,
  PageHeader,
  page,
  SelectMenu,
  Skeleton,
  usePageName,
} from "../ui";

const inline = field.replace("w-full ", "");

const SKIPPED: Record<string, string> = {
  no_local_provider: t(
    "이 Mac이나 내 네트워크의 모델이 없어 요약하지 않았어요. 아래 기록은 그대로 볼 수 있어요.",
    "There's no model on this Mac or your network, so your week wasn't summarized. The records below are still here.",
  ),
  model_error: t(
    "모델이 답하지 못했어요. 잠시 뒤 다시 해 보세요.",
    "The model didn't answer. Try again in a moment.",
  ),
  empty: t(
    "지난 7일 동안 기록이 없어 요약할 것이 없어요.",
    "Nothing was recorded in the past 7 days, so there's nothing to summarize.",
  ),
};

const dayFormat = new Intl.DateTimeFormat(locale(), {
  month: "numeric",
  day: "numeric",
});

function Section({
  title,
  count,
  children,
}: {
  title: string;
  count: number;
  children: ReactNode;
}) {
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-2">
      <h2 className="m-0 text-[13.5px] font-medium text-ink">
        {title}{" "}
        <span className="font-normal text-meta tabular-nums">{count}</span>
      </h2>
      {count === 0 ? (
        <Empty>{t("없어요.", "None.")}</Empty>
      ) : (
        <ul className="m-0 flex list-none flex-col p-0">{children}</ul>
      )}
    </section>
  );
}

function Row({
  when,
  children,
}: {
  when?: string | null;
  children: ReactNode;
}) {
  return (
    <li className="flex min-h-9 items-center gap-2 border-b border-line-soft text-[13.5px] last:border-b-0">
      <span className="min-w-0 flex-1 select-text">{children}</span>
      {when && (
        <span className="shrink-0 tabular-nums text-[12px] text-meta">
          {formatTime(when)}
        </span>
      )}
    </li>
  );
}

const asked = (a: Approval) => {
  const p = a.payload_json as Record<string, string | undefined>;
  return p.question ?? p.title ?? p.tool ?? t("요청", "Request");
};

function decided(a: Approval) {
  const p = a.payload_json as { choice?: string; note?: string };
  return (
    p.choice ??
    p.note ??
    (a.status === "approved" ? t("승인", "Approved") : t("거절", "Declined"))
  );
}

/** "예약한 후속 질문": Argos asks this once, at that time, in that space. */
function FollowUpForm() {
  const { data: spaces = [] } = useSpaces();
  const create = useCreateFollowUp();
  const [spaceId, setSpaceId] = useState<string>();
  const [prompt, setPrompt] = useState("");
  const [day, setDay] = useState("");
  const [time, setTime] = useState("09:00");
  const target = spaceId ?? spaces.find((s) => s.kind === "system")?.id;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!target || !prompt.trim() || !day) return;
    create.mutate(
      {
        space_id: target,
        prompt: prompt.trim(),
        due_at: new Date(`${day}T${time || "09:00"}`).toISOString(),
      },
      { onSuccess: () => setPrompt("") },
    );
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <input
        aria-label={t("후속 질문", "Follow-up")}
        className={field}
        placeholder={t(
          "나중에 물어볼 것 (예: 발표는 어땠어? 다음 할 일 정리할까?)",
          "What to ask you later (e.g. How did the talk go? What's next?)",
        )}
        value={prompt}
        onChange={(e) => setPrompt(e.target.value)}
      />
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-[180px]">
          <SelectMenu
            label={t("물어볼 스페이스", "Space to ask in")}
            value={target}
            options={spaces.map((s) => ({
              value: s.id,
              label: s.kind === "system" ? t("오늘", "Today") : s.name,
            }))}
            onChange={setSpaceId}
          />
        </div>
        <input
          type="date"
          aria-label={t("물어볼 날짜", "Date to ask")}
          className={`${inline} w-[150px]`}
          value={day}
          onChange={(e) => setDay(e.target.value)}
          required
        />
        <input
          type="time"
          aria-label={t("물어볼 시각", "Time to ask")}
          className={`${inline} w-[110px]`}
          value={time}
          onChange={(e) => setTime(e.target.value)}
        />
        <button
          type="submit"
          className={`${btn.cta} ml-auto`}
          disabled={!prompt.trim() || !day || create.isPending}
        >
          {t("예약하기", "Schedule")}
        </button>
      </div>
      <ErrorText error={create.error} />
    </form>
  );
}

/** 주간 회고: the last 7 days from the database, an optional local summary, and the
 * follow-up questions Argos promised to ask. */
export function ReviewPage() {
  usePageName(t("주간 회고", "Weekly review"));
  const { data: week, isPending } = useWeeklyReview();
  const { data: followUps = [] } = useFollowUps();
  const summarize = useSummarizeWeek();
  const summary = summarize.data;
  const open = week
    ? week.open_approvals.length +
      week.overdue_tasks.length +
      week.open_follow_ups.length
    : 0;
  return (
    <div className={`${page} gap-8 pb-10`}>
      <PageHeader title={t("주간 회고", "Weekly review")}>
        {week && (
          <span className="shrink-0 pt-2.5 text-[13.5px] whitespace-nowrap text-meta tabular-nums max-md:hidden">
            {dayFormat.format(new Date(week.since))} –{" "}
            {dayFormat.format(new Date(week.until))}
          </span>
        )}
        <button
          type="button"
          className={btn.outline}
          disabled={summarize.isPending}
          title={t(
            "이 Mac이나 내 네트워크의 모델만 써요",
            "Uses only models on this Mac or your network",
          )}
          onClick={() => summarize.mutate(undefined)}
        >
          {summarize.isPending ? (
            <span className="working-text">
              {t("요약하는 중…", "Summarizing…")}
            </span>
          ) : (
            t("로컬 모델로 요약", "Summarize locally")
          )}
        </button>
      </PageHeader>

      {(summary || summarize.error) && (
        <section
          aria-label={t("요약", "Summary")}
          aria-live="polite"
          className={`${card} flex flex-col gap-1 p-5`}
        >
          <ErrorText error={summarize.error} />
          {summary?.summary ? (
            <>
              <p className="content-in m-0 text-[15px] leading-relaxed text-text select-text">
                {summary.summary}
              </p>
              {summary.model && (
                <p className="m-0 tabular-nums text-[12px] text-meta">
                  {summary.model}
                </p>
              )}
            </>
          ) : (
            summary?.skipped && (
              <p className="m-0 text-[13.5px] text-meta">
                {SKIPPED[summary.skipped] ?? summary.skipped}
              </p>
            )
          )}
        </section>
      )}

      {isPending ? (
        <Skeleton />
      ) : !week ? (
        <Empty>
          {t("기록을 불러오지 못했어요.", "Couldn't load your week.")}
        </Empty>
      ) : (
        <div className="content-in grid grid-cols-2 gap-x-10 gap-y-8 max-md:grid-cols-1">
          <Section
            title={t("완료한 일", "Completed tasks")}
            count={week.done_tasks.length}
          >
            {week.done_tasks.map((t) => (
              <Row key={t.id} when={t.updated_at}>
                {t.title}
              </Row>
            ))}
          </Section>
          <Section
            title={t("내린 결정", "Decisions")}
            count={week.decisions.length}
          >
            {week.decisions.map((a) => (
              <Row key={a.id} when={a.resolved_at}>
                {asked(a)} <span className="text-text-3">→ {decided(a)}</span>
              </Row>
            ))}
          </Section>
          <Section
            title={t("새로 기억한 것", "New memories")}
            count={week.memories.length}
          >
            {week.memories.map((m) => (
              <Row key={m.id} when={m.created_at}>
                {m.content}
              </Row>
            ))}
          </Section>
          <Section title={t("아직 안 끝난 것", "Still open")} count={open}>
            {week.open_approvals.map((a) => (
              <Row key={a.id} when={a.created_at}>
                <span className="text-text-3">
                  {t("결정 대기", "Undecided")}
                </span>{" "}
                {asked(a)}
              </Row>
            ))}
            {week.overdue_tasks.map((task) => (
              <Row key={task.id} when={task.due_at}>
                <span className="text-danger">{t("마감 지남", "Overdue")}</span>{" "}
                {task.title}
              </Row>
            ))}
            {week.open_follow_ups.map((f) => (
              <Row key={f.id} when={f.due_at}>
                <span className="text-text-3">
                  {t("후속 질문", "Follow-up")}
                </span>{" "}
                {f.prompt}
              </Row>
            ))}
          </Section>
        </div>
      )}

      <section
        aria-label={t("예약한 후속 질문", "Scheduled follow-ups")}
        className="flex flex-col gap-4 border-t border-line-soft pt-6"
      >
        <h2 className="m-0 text-[13.5px] font-medium text-ink">
          {t("예약한 후속 질문", "Scheduled follow-ups")}
        </h2>
        <FollowUpForm />
        {followUps.length === 0 ? (
          <Empty>
            {t(
              "예약한 후속 질문이 없어요. 에이전트도 대화 중에 예약할 수 있어요.",
              "No follow-ups scheduled. Agents can schedule them during a conversation too.",
            )}
          </Empty>
        ) : (
          <div className="flex flex-col gap-3">
            {followUps.map((f) => (
              <div
                key={f.id}
                className="rounded-2xl border border-line-soft bg-card p-4"
              >
                <FollowUpCard followUp={f} />
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
