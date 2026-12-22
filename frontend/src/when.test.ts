import { expect, test } from "vitest";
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
