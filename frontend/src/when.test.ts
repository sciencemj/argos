import { expect, test } from "vitest";
import { english } from "./test-utils";
import {
  countWord,
  daysUntil,
  dueGroup,
  formatDay,
  formatSpan,
  subject,
} from "./when";

const now = new Date(2026, 11, 22, 15, 0); // a Tuesday
const at = (day: number, hour = 12, month = 11) =>
  new Date(2026, month, day, hour);

test("days are named by how close they are", () => {
  expect(daysUntil(at(23, 0), now)).toBe(1); // nine hours away, still tomorrow
  expect(
    [21, 22, 23, 24, 26, 29].map((day) => formatDay(at(day), now)),
  ).toEqual(["어제", "오늘", "내일", "모레", "토요일", "12월 29일"]);
  expect(formatDay(new Date(2027, 0, 5), now)).toBe("2027년 1월 5일");
});

test("due times fall into the groups the task list shows", () => {
  const group = (d: Date) => dueGroup(d.toISOString(), now);
  expect(group(at(22, 14))).toBe("late"); // earlier today
  expect(group(at(22, 23))).toBe("today");
  expect(group(at(28))).toBe("week");
  expect(group(at(29))).toBe("later");
  expect(dueGroup(null, now)).toBe("none");
});

test("spans, small counts and particles read as Korean", () => {
  expect(formatSpan(160 * 60_000)).toBe("2시간 40분");
  expect(formatSpan(1000)).toBe("1분");
  expect(formatSpan(120 * 60_000)).toBe("2시간");
  expect([1, 4, 5].map(countWord)).toEqual(["하나", "넷", "5개"]);
  expect([subject("튜터"), subject("논문봇"), subject("Argos")]).toEqual([
    "튜터가",
    "논문봇이",
    "Argos가",
  ]);
});

test("the same in English", async () => {
  await english();
  const en = await import("./when");
  expect(
    [21, 22, 23, 24, 26, 29].map((day) => en.formatDay(at(day), now)),
  ).toEqual([
    "Yesterday",
    "Today",
    "Tomorrow",
    "Thursday",
    "Saturday",
    "Dec 29",
  ]);
  expect(en.formatDay(new Date(2027, 0, 5), now)).toBe("Jan 5, 2027");
  // The clock stays 24-hour.
  expect(en.formatWhen(at(22, 17).toISOString(), now)).toBe("Today, 17:00");
  expect(en.formatClock(at(22, 0))).toBe("00:00");
  expect([160, 0, 120].map((m) => en.formatSpan(m * 60_000))).toEqual([
    "2 hr 40 min",
    "1 min",
    "2 hr",
  ]);
  expect([1, 4, 5].map(en.countWord)).toEqual(["one", "four", "5"]);
  expect(en.subject("Tutor")).toBe("Tutor");
  expect(en.DUE_GROUPS.map(([, name]) => name)).toEqual([
    "Overdue",
    "Today",
    "Next 7 days",
    "Later",
    "No date",
  ]);
});
