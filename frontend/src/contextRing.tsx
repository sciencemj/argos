import { useEffect, useRef, useState } from "react";
import { ACTIVE, type Pin, type Run } from "./api";
import { locale, t } from "./i18n";

const NEARLY_FULL = 0.9;
const R = 7;
const ROUND = 2 * Math.PI * R;

/** 12,400, not 12,437: the counts are estimates in part. */
const about = (n: number) =>
  (n < 1000 ? n : Math.round(n / 100) * 100).toLocaleString(locale());

/** How much of what the model may read at once the last request of this conversation took:
 * the system prompt, tools, memories, the conversation and the answer. `runs` are the
 * conversation's, newest first; `pin` the model chosen for the next message. */
export function ContextRing({ runs, pin }: { runs: Run[]; pin?: Pin }) {
  const [shown, setShown] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!shown) return;
    const away = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) setShown(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [shown]);
  // A run that is still before its first request, or ended there, has none.
  const run = runs.find((r) => r.context_used != null && r.context_room);
  const used = run?.context_used ?? 0;
  const room = run?.context_room ?? 0;
  const part = run ? Math.min(used / room, 1) : 0;
  const amount = t(
    `약 ${about(used)} / ${about(room)}토큰 (${Math.round(part * 100)}%)`,
    `About ${about(used)} / ${about(room)} tokens (${Math.round(part * 100)}%)`,
  );
  const other =
    run &&
    pin &&
    (pin.provider_id !== run.provider_id || pin.model_id !== run.model_id);
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: watches the button inside it
    <div
      ref={root}
      className="relative shrink-0"
      onPointerEnter={(event) => {
        if (event.pointerType === "mouse") setShown(true);
      }}
      onPointerLeave={() => setShown(false)}
      onFocus={() => setShown(true)}
      onBlur={() => setShown(false)}
      onKeyDown={(event) => {
        if (event.key === "Escape") setShown(false);
      }}
    >
      <button
        type="button"
        aria-label={t(
          `대화가 차지한 길이: ${run ? amount : "아직 몰라요"}`,
          `Conversation length: ${run ? amount : "not known yet"}`,
        )}
        className="flex size-8 cursor-pointer items-center justify-center rounded-lg transition-colors hover:bg-inset"
        onClick={() => setShown(true)}
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 18 18"
          className="size-[18px] -rotate-90 fill-none stroke-[2.5]"
        >
          <circle cx="9" cy="9" r={R} className="stroke-step-2" />
          {run && (
            <circle
              cx="9"
              cy="9"
              r={R}
              data-testid="context-used"
              strokeDasharray={`${part * ROUND} ${ROUND}`}
              className={`transition-[stroke-dasharray] duration-300 motion-reduce:transition-none ${part >= NEARLY_FULL ? "stroke-warn" : "stroke-text-2"}`}
            />
          )}
        </svg>
      </button>
      {shown && (
        <div
          role="tooltip"
          className="menu-motion glass absolute right-0 bottom-full z-30 mb-1 flex w-[272px] origin-bottom-right flex-col gap-1 rounded-2xl border border-line bg-card px-4 py-3 shadow-lift"
        >
          {run && (
            <span className="text-[13.5px] font-medium text-ink tabular-nums">
              {amount}
            </span>
          )}
          <span className="text-[12px] break-keep text-text-2">
            {!run
              ? t(
                  "모델이 한 번에 읽을 수 있는 길이 중 이 대화가 얼마나 쓰는지 첫 답부터 보여요.",
                  "The model can only read so much at once. From the first answer on, this shows how much of that the conversation uses.",
                )
              : ACTIVE.has(run.status)
                ? t(
                    "지금 쓰는 답까지 모델이 읽고 쓴 양이에요.",
                    "What the model has read and written, including the answer in progress.",
                  )
                : other
                  ? t(
                      "다른 모델이 쓴 마지막 답의 값이에요. 지금 고른 모델의 값은 다음 답부터 보여요.",
                      "This is from the last answer, by another model. The model you chose shows its own from the next answer on.",
                    )
                  : t(
                      "마지막 답까지 모델이 읽고 쓴 양이에요.",
                      "What the model read and wrote, up to the last answer.",
                    )}
            {run &&
              t(
                " 지난 대화가 절반쯤 차지하면 앞부분은 요약해서 읽어요.",
                " Once the past conversation fills about half, its beginning is read as a summary.",
              )}
          </span>
        </div>
      )}
    </div>
  );
}
