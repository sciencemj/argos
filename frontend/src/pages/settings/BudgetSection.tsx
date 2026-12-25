import { type FormEvent, useState } from "react";
import {
  type Budget,
  type BudgetPatch,
  useBudgets,
  useBudgetUsage,
  usePatchBudget,
} from "../../api";
import { locale, t } from "../../i18n";
import { CheckIcon } from "../../icons";
import { btn, card, ErrorText, field, label, SectionTitle } from "../../ui";

type Field =
  | "daily_token_limit"
  | "monthly_cost_usd_limit"
  | "max_concurrent_jobs";

const FIELDS: [Field, string, string][] = [
  [
    "daily_token_limit",
    t("하루 클라우드 토큰 한도", "Daily cloud token limit"),
    t("비우면 제한 없음", "Blank for no limit"),
  ],
  [
    "monthly_cost_usd_limit",
    t("한 달 클라우드 비용 한도 ($)", "Monthly cloud cost limit ($)"),
    t("비우면 제한 없음", "Blank for no limit"),
  ],
  [
    "max_concurrent_jobs",
    t("동시에 실행할 작업 수", "Jobs to run at once"),
    t("비우면 제한 없음", "Blank for no limit"),
  ],
];

const number = new Intl.NumberFormat(locale());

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
      <div className="flex items-baseline justify-between gap-2 text-[12px]">
        <span className="text-text-2">{text}</span>
        <span className="font-mono text-[12px] text-meta">
          {limit == null
            ? t("제한 없음", "No limit")
            : `${Math.round(ratio * 100)}%`}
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
            className="content-in inline-flex items-center gap-1 text-[12px] text-meta"
          >
            <span className="success-check">
              <CheckIcon size={14} />
            </span>
            {t("저장했어요.", "Saved.")}
          </span>
        )}
        <button
          type="submit"
          className={btn.outline}
          disabled={patch.isPending}
        >
          {t("예산 저장", "Save budget")}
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
      <SectionTitle
        id="budgets"
        title={t("예산과 자원", "Budget and resources")}
        hint={t(
          "클라우드 한도를 넘으면 빠른 로컬 모델로 바꿔 답합니다. 로컬 모델은 세지 않아요.",
          "When a cloud limit is reached, the fast local model answers instead. Local models don't count.",
        )}
      />
      {usage && (
        <div className="flex flex-col gap-3">
          <Meter
            used={usage.today_tokens}
            limit={usage.daily_token_limit}
            text={t(
              `오늘 토큰 ${number.format(usage.today_tokens)}${
                usage.daily_token_limit != null
                  ? ` / ${number.format(usage.daily_token_limit)}`
                  : ""
              }`,
              `Tokens today: ${number.format(usage.today_tokens)}${
                usage.daily_token_limit != null
                  ? ` / ${number.format(usage.daily_token_limit)}`
                  : ""
              }`,
            )}
          />
          <Meter
            used={usage.month_cost_usd}
            limit={usage.monthly_cost_usd_limit}
            text={t(
              `이번 달 $${usage.month_cost_usd.toFixed(2)}${
                usage.monthly_cost_usd_limit != null
                  ? ` / $${usage.monthly_cost_usd_limit}`
                  : ""
              }`,
              `This month: $${usage.month_cost_usd.toFixed(2)}${
                usage.monthly_cost_usd_limit != null
                  ? ` / $${usage.monthly_cost_usd_limit}`
                  : ""
              }`,
            )}
          />
        </div>
      )}
      {policy && <BudgetForm key={policy.updated_at} policy={policy} />}
    </section>
  );
}
