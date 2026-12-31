// Times the way people say them. All in the viewer's timezone.
import { locale, t } from "./i18n";

const clock = new Intl.DateTimeFormat(locale(), {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const weekday = new Intl.DateTimeFormat(locale(), { weekday: "long" });
const month = t("long", "short"); // 1월 5일, Jan 5
const monthDay = new Intl.DateTimeFormat(locale(), {
  month,
  day: "numeric",
});
const fullDay = new Intl.DateTimeFormat(locale(), {
  year: "numeric",
  month,
  day: "numeric",
});

export const formatClock = (at: Date) => clock.format(at);

/** Whole calendar days from `now` to `at` (yesterday is -1). */
export function daysUntil(at: Date, now: Date): number {
  const midnight = (d: Date) =>
    Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  return Math.round((midnight(at) - midnight(now)) / 86_400_000);
}

const NEAR = t<Record<number, string>>(
  { [-1]: "어제", 0: "오늘", 1: "내일", 2: "모레" },
  { [-1]: "Yesterday", 0: "Today", 1: "Tomorrow" },
);

/** "오늘", "어제", "목요일" (this coming week), "1월 5일", "2027년 1월 5일"; "Today",
 * "Yesterday", "Thursday", "Jan 5", "Jan 5, 2027". */
export function formatDay(at: Date, now: Date): string {
  const days = daysUntil(at, now);
  if (days in NEAR) return NEAR[days];
  if (days > 0 && days < 7) return weekday.format(at);
  return (at.getFullYear() === now.getFullYear() ? monthDay : fullDay).format(
    at,
  );
}

/** "오늘 17:30"; "Today, 17:30". */
export const formatWhen = (iso: string, now = new Date()) =>
  `${formatDay(new Date(iso), now)}${t(" ", ", ")}${clock.format(new Date(iso))}`;

/** "2시간 40분", "25분"; "2 hr 40 min", "25 min". Never less than a minute. */
export function formatSpan(ms: number): string {
  const minutes = Math.max(1, Math.ceil(ms / 60_000));
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return t(`${rest}분`, `${rest} min`);
  return rest
    ? t(`${hours}시간 ${rest}분`, `${hours} hr ${rest} min`)
    : t(`${hours}시간`, `${hours} hr`);
}

const FEW = t(
  ["", "하나", "둘", "셋", "넷"],
  ["", "one", "two", "three", "four"],
);
/** "하나", "둘"… then "5개"; "one", "two"… then "5" (the noun follows). */
export const countWord = (n: number) => FEW[n] ?? t(`${n}개`, `${n}`);

export type DueGroup = "late" | "today" | "week" | "later" | "none";
export const DUE_GROUPS: [DueGroup, string][] = [
  ["late", t("지난 마감", "Overdue")],
  ["today", t("오늘", "Today")],
  ["week", t("7일 안", "Next 7 days")],
  ["later", t("나중", "Later")],
  ["none", t("날짜 없음", "No date")],
];

export function dueGroup(due: string | null, now: Date): DueGroup {
  if (!due) return "none";
  const at = new Date(due);
  if (at < now) return "late";
  const days = daysUntil(at, now);
  return days === 0 ? "today" : days < 7 ? "week" : "later";
}

/** "튜터가", "봇이": the subject particle; a name without Hangul takes 가. English has
 * none: the name alone. */
export function subject(name: string): string {
  const code = name.charCodeAt(name.length - 1) - 0xac00;
  const closed = code >= 0 && code < 11_172 && code % 28 !== 0;
  return t(`${name}${closed ? "이" : "가"}`, name);
}
