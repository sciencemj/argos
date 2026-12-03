import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test } from "vitest";
import type { Task } from "../api";
import { Capped, splitDue } from "./TodayPage";

beforeEach(() => localStorage.setItem("argos-language", "ko"));
afterEach(cleanup);

const task = (id: string, due: string) =>
  ({ id, due_at: due, status: "todo", channel_id: "c" }) as unknown as Task;

test("overdue deadlines are their own group, not 'within 3 days'", () => {
  const now = new Date("2026-12-04T03:00:00Z");
  const { upcoming, overdue } = splitDue(
    [
      task("old", "2026-09-21T14:59:00Z"),
      task("today", "2026-12-04T14:59:00Z"),
      task("soon", "2026-12-06T14:59:00Z"),
    ],
    now,
  );
  expect(upcoming.map((x) => x.id)).toEqual(["today", "soon"]);
  expect(overdue.map((x) => x.id)).toEqual(["old"]);
});

test("a long list shows five, the rest behind 'N개 더 보기'", () => {
  const items = Array.from({ length: 8 }, (_, i) => `item ${i}`);
  render(<Capped items={items} render={(x) => <p key={x}>{x}</p>} />);
  expect(screen.getAllByText(/^item/)).toHaveLength(5);
  fireEvent.click(screen.getByRole("button", { name: "3개 더 보기" }));
  expect(screen.getAllByText(/^item/)).toHaveLength(8);
  fireEvent.click(screen.getByRole("button", { name: "접기" }));
  expect(screen.getAllByText(/^item/)).toHaveLength(5);
});

test("five or fewer: no toggle", () => {
  render(<Capped items={["a", "b"]} render={(x) => <p key={x}>{x}</p>} />);
  expect(screen.queryByRole("button")).toBeNull();
});
