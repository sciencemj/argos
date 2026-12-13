import { type FormEvent, useState } from "react";
import {
  type Budget,
  type BudgetPatch,
  useBudgets,
  useBudgetUsage,
  usePatchBudget,
} from "../../api";
import { CheckIcon } from "../../icons";
import { btn, card, ErrorText, field, label } from "../../ui";

type Field =
  | "daily_token_limit"
  | "monthly_cost_usd_limit"
  | "idle_unload_minutes"
  | "max_concurrent_jobs";

const FIELDS: [Field, string, string][] = [
  ["daily_token_limit", "하루 클라우드 토큰 한도", "비우면 제한 없음"],
  [
    "monthly_cost_usd_limit",
    "한 달 클라우드 비용 한도 ($)",
    "비우면 제한 없음",
  ],
  [
    "idle_unload_minutes",
    "앱 안 모델 내리기 (분)",
    "쓰지 않으면 메모리에서 내림, 기본 1분",
  ],
  ["max_concurrent_jobs", "동시에 실행할 작업 수", "비우면 제한 없음"],
];

const number = new Intl.NumberFormat("ko-KR");

function Meter({
  used,
  limit,
  text,
}: {
  used: number;
  limit?: number | null;
  text: string;
}) {
  // 0 is a real limit (no cloud at all), not "no limit".
  const ratio = limit == null ? 0 : limit === 0 ? 1 : Math.min(1, used / limit);
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-baseline justify-between gap-2 text-[12.5px]">
        <span className="text-text-2">{text}</span>
        <span className="font-mono text-[12px] text-meta">
          {limit == null ? "제한 없음" : `${Math.round(ratio * 100)}%`}
        </span>
      </div>
      {/* The numbers above say it in words; the bar is decoration. */}
      <div
        aria-hidden="true"
        className="h-1.5 overflow-hidden rounded-full bg-inset"
      >
        <div
          className={`h-full rounded-full ${ratio >= 1 ? "bg-danger" : "bg-text-3"}`}
          style={{ width: `${ratio * 100}%` }}
        />
      </div>
    </div>
  );
}

function BudgetForm({ policy }: { policy: Budget }) {
  const patch = usePatchBudget();
  const [values, setValues] = useState<Record<Field, string>>(() => {
    const out = {} as Record<Field, string>;
    for (const [key] of FIELDS)
      out[key] = policy[key] == null ? "" : String(policy[key]);
    return out;
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const body: BudgetPatch = { scope: "global" };
    for (const [key] of FIELDS)
      (body as Record<string, number | null>)[key] =
        values[key].trim() === "" ? null : Number(values[key]);
    patch.mutate(body);
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <div className="grid gap-4 sm:grid-cols-2">
        {FIELDS.map(([key, text, hint]) => (
          <label key={key} className="flex flex-col gap-1">
            <span className={label}>{text}</span>
            <input
              className={field}
              type="number"
              min={key === "max_concurrent_jobs" ? 1 : 0}
              step="any"
              inputMode="decimal"
              value={values[key]}
              placeholder={hint}
              onChange={(e) => setValues({ ...values, [key]: e.target.value })}
            />
          </label>
        ))}
      </div>
      <ErrorText error={patch.error} />
      <div className="flex items-center justify-end gap-3">
        {patch.isSuccess && (
          <span
            role="status"
            className="content-in inline-flex items-center gap-1 text-[12.5px] text-meta"
          >
            <span className="success-check">
              <CheckIcon size={14} />
            </span>
            저장했어요.
          </span>
        )}
        <button
          type="submit"
          className={btn.outline}
          disabled={patch.isPending}
        >
          예산 저장
        </button>
      </div>
    </form>
  );
}

export function BudgetSection() {
  const { data: budgets } = useBudgets();
  const { data: usage } = useBudgetUsage();
  const policy = budgets?.find((b) => b.scope === "global");
  return (
    <section
      aria-labelledby="budgets"
      className={`${card} flex flex-col gap-4 p-5`}
    >
      <div className="flex flex-col gap-1">
        <h2 id="budgets" className="m-0 text-[15px] font-medium text-ink">
          예산과 자원
        </h2>
        <p className="m-0 text-[12.5px] text-meta">
          클라우드 한도를 넘으면 빠른 로컬 모델로 바꿔 답합니다. 로컬 모델은
          세지 않아요.
        </p>
      </div>
      {usage && (
        <div className="flex flex-col gap-3">
          <Meter
            used={usage.today_tokens}
            limit={usage.daily_token_limit}
            text={`오늘 토큰 ${number.format(usage.today_tokens)}${
              usage.daily_token_limit != null
                ? ` / ${number.format(usage.daily_token_limit)}`
                : ""
            }`}
          />
          <Meter
            used={usage.month_cost_usd}
            limit={usage.monthly_cost_usd_limit}
            text={`이번 달 $${usage.month_cost_usd.toFixed(2)}${
              usage.monthly_cost_usd_limit != null
                ? ` / $${usage.monthly_cost_usd_limit}`
                : ""
            }`}
          />
        </div>
      )}
      {policy && <BudgetForm key={policy.updated_at} policy={policy} />}
    </section>
  );
}
