// Times the way people say them. All in the viewer's timezone.

const clock = new Intl.DateTimeFormat("ko-KR", {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const weekday = new Intl.DateTimeFormat("ko-KR", { weekday: "long" });
const monthDay = new Intl.DateTimeFormat("ko-KR", {
  month: "long",
  day: "numeric",
});
const fullDay = new Intl.DateTimeFormat("ko-KR", {
  year: "numeric",
  month: "long",
  day: "numeric",
});

export const formatClock = (at: Date) => clock.format(at);

/** Whole calendar days from `now` to `at` (yesterday is -1). */
export function daysUntil(at: Date, now: Date): number {
  const midnight = (d: Date) =>
    Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  return Math.round((midnight(at) - midnight(now)) / 86_400_000);
}

const NEAR: Record<number, string> = {
  [-1]: "어제",
  0: "오늘",
  1: "내일",
  2: "모레",
};

/** "오늘", "어제", "목요일" (this coming week), "1월 5일", "2027년 1월 5일". */
export function formatDay(at: Date, now: Date): string {
  const days = daysUntil(at, now);
  if (days in NEAR) return NEAR[days];
  if (days > 0 && days < 7) return weekday.format(at);
  return (at.getFullYear() === now.getFullYear() ? monthDay : fullDay).format(
    at,
  );
}

export const formatWhen = (iso: string, now = new Date()) =>
  `${formatDay(new Date(iso), now)} ${clock.format(new Date(iso))}`;

/** "2시간 40분", "25분"; never less than a minute. */
export function formatSpan(ms: number): string {
  const minutes = Math.max(1, Math.ceil(ms / 60_000));
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return `${rest}분`;
  return rest ? `${hours}시간 ${rest}분` : `${hours}시간`;
}

const FEW = ["", "하나", "둘", "셋", "넷"];
/** "하나", "둘"… then "5개". */
export const countWord = (n: number) => FEW[n] ?? `${n}개`;

export type DueGroup = "late" | "today" | "week" | "later" | "none";
export const DUE_GROUPS: [DueGroup, string][] = [
  ["late", "지난 마감"],
  ["today", "오늘"],
  ["week", "7일 안"],
  ["later", "나중"],
  ["none", "날짜 없음"],
];

export function dueGroup(due: string | null, now: Date): DueGroup {
  if (!due) return "none";
  const at = new Date(due);
  if (at < now) return "late";
  const days = daysUntil(at, now);
  return days === 0 ? "today" : days < 7 ? "week" : "later";
}

/** "튜터가", "봇이": the subject particle; a name without Hangul takes 가. */
export function subject(name: string): string {
  const code = name.charCodeAt(name.length - 1) - 0xac00;
  const closed = code >= 0 && code < 11_172 && code % 28 !== 0;
  return `${name}${closed ? "이" : "가"}`;
}
