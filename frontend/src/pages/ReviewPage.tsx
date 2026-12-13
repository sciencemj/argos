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
import {
  btn,
  card,
  Empty,
  ErrorText,
  field,
  formatTime,
  SelectMenu,
  Skeleton,
} from "../ui";

const inline = field.replace("w-full ", "");

const SKIPPED: Record<string, string> = {
  no_local_provider:
    "이 Mac이나 내 네트워크의 모델이 없어 요약하지 않았어요. 아래 기록은 그대로 볼 수 있어요.",
  model_error: "모델이 답하지 못했어요. 잠시 뒤 다시 해 보세요.",
  empty: "지난 7일 동안 기록이 없어 요약할 것이 없어요.",
};

const dayFormat = new Intl.DateTimeFormat("ko-KR", {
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
    <section aria-label={title} className={`${card} flex flex-col gap-2 p-5`}>
      <h2 className="m-0 text-[13.5px] font-medium text-ink">
        {title} <span className="font-mono text-meta">{count}</span>
      </h2>
      {count === 0 ? (
        <Empty>없어요.</Empty>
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
        <span className="shrink-0 font-mono text-[11.5px] text-meta">
          {formatTime(when)}
        </span>
      )}
    </li>
  );
}

const asked = (a: Approval) => {
  const p = a.payload_json as Record<string, string | undefined>;
  return p.question ?? p.title ?? p.tool ?? "요청";
};

function decided(a: Approval) {
  const p = a.payload_json as { choice?: string; note?: string };
  return p.choice ?? p.note ?? (a.status === "approved" ? "승인" : "거절");
}

/** "후속 질문 약속": Argos asks this once, at that time, in that space. */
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
        aria-label="후속 질문"
        className={field}
        placeholder="나중에 물어볼 것 (예: 발표는 어땠어? 다음 할 일 정리할까?)"
        value={prompt}
        onChange={(e) => setPrompt(e.target.value)}
      />
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-[180px]">
          <SelectMenu
            label="물어볼 영역"
            value={target}
            options={spaces.map((s) => ({
              value: s.id,
              label: s.kind === "system" ? "오늘" : s.name,
            }))}
            onChange={setSpaceId}
          />
        </div>
        <input
          type="date"
          aria-label="물어볼 날짜"
          className={`${inline} w-[150px]`}
          value={day}
          onChange={(e) => setDay(e.target.value)}
          required
        />
        <input
          type="time"
          aria-label="물어볼 시각"
          className={`${inline} w-[110px]`}
          value={time}
          onChange={(e) => setTime(e.target.value)}
        />
        <button
          type="submit"
          className={`${btn.cta} ml-auto`}
          disabled={!prompt.trim() || !day || create.isPending}
        >
          약속하기
        </button>
      </div>
      <ErrorText error={create.error} />
    </form>
  );
}

/** 주간 회고: the last 7 days from the database, an optional local summary, and the
 * follow-up questions Argos promised to ask. */
export function ReviewPage() {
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
    <div className="mx-auto flex w-full max-w-[960px] flex-col gap-6 px-10 py-10 max-md:px-4 max-md:py-6">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1">
          <h1 className="m-0 text-[28px] font-light tracking-[-0.02em] text-ink">
            주간 회고
          </h1>
          {week && (
            <p className="m-0 font-mono text-[12px] text-meta">
              {dayFormat.format(new Date(week.since))} –{" "}
              {dayFormat.format(new Date(week.until))} · 지난 7일
            </p>
          )}
        </div>
        <button
          type="button"
          className={`${btn.outline} ml-auto`}
          disabled={summarize.isPending}
          title="이 Mac이나 내 네트워크의 모델만 써요"
          onClick={() => summarize.mutate(undefined)}
        >
          {summarize.isPending ? (
            <span className="working-text">요약하는 중…</span>
          ) : (
            "로컬 모델로 요약"
          )}
        </button>
      </div>

      {(summary || summarize.error) && (
        <section
          aria-label="요약"
          aria-live="polite"
          className={`${card} flex flex-col gap-1 p-5`}
        >
          <ErrorText error={summarize.error} />
          {summary?.summary ? (
            <>
              <p className="content-in m-0 text-[14px] leading-relaxed text-text select-text">
                {summary.summary}
              </p>
              {summary.model && (
                <p className="m-0 font-mono text-[11.5px] text-meta">
                  {summary.model}
                </p>
              )}
            </>
          ) : (
            summary?.skipped && (
              <p className="m-0 text-[13px] text-meta">
                {SKIPPED[summary.skipped] ?? summary.skipped}
              </p>
            )
          )}
        </section>
      )}

      {isPending ? (
        <Skeleton />
      ) : !week ? (
        <Empty>기록을 불러오지 못했어요.</Empty>
      ) : (
        <div className="content-in grid grid-cols-2 gap-4 max-md:grid-cols-1">
          <Section title="완료한 일" count={week.done_tasks.length}>
            {week.done_tasks.map((t) => (
              <Row key={t.id} when={t.updated_at}>
                {t.title}
              </Row>
            ))}
          </Section>
          <Section title="내린 결정" count={week.decisions.length}>
            {week.decisions.map((a) => (
              <Row key={a.id} when={a.resolved_at}>
                {asked(a)} <span className="text-text-3">→ {decided(a)}</span>
              </Row>
            ))}
          </Section>
          <Section title="새로 기억한 것" count={week.memories.length}>
            {week.memories.map((m) => (
              <Row key={m.id} when={m.created_at}>
                {m.content}
              </Row>
            ))}
          </Section>
          <Section title="남은 질문 · 미결" count={open}>
            {week.open_approvals.map((a) => (
              <Row key={a.id} when={a.created_at}>
                <span className="text-cta">결정 대기</span> {asked(a)}
              </Row>
            ))}
            {week.overdue_tasks.map((t) => (
              <Row key={t.id} when={t.due_at}>
                <span className="text-danger">마감 지남</span> {t.title}
              </Row>
            ))}
            {week.open_follow_ups.map((f) => (
              <Row key={f.id} when={f.due_at}>
                <span className="text-text-3">후속 질문</span> {f.prompt}
              </Row>
            ))}
          </Section>
        </div>
      )}

      <section
        aria-label="후속 질문 약속"
        className={`${card} flex flex-col gap-4 p-5`}
      >
        <h2 className="m-0 text-[13.5px] font-medium text-ink">
          후속 질문 약속
        </h2>
        <FollowUpForm />
        {followUps.length === 0 ? (
          <Empty>
            약속한 후속 질문이 없어요. 에이전트도 대화 중에 약속할 수 있어요.
          </Empty>
        ) : (
          <div className="flex flex-col gap-2">
            {followUps.map((f) => (
              <FollowUpCard key={f.id} followUp={f} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
