import { expect, test } from "vitest";
import type { Task } from "../api";
import { nearestDue } from "./Sidebar";

const task = (channel: string, due: string, status = "todo") =>
  ({ channel_id: channel, due_at: due, status }) as unknown as Task;

test("a channel badge prefers the nearest upcoming deadline over past ones", () => {
  const now = new Date("2026-12-04T03:00:00Z");
  const due = nearestDue(
    [
      task("os", "2026-10-06T14:59:00Z"), // D+59
      task("os", "2026-12-09T14:59:00Z"), // D-5
      task("os", "2026-12-06T14:59:00Z"), // D-2
      task("db", "2026-10-06T14:59:00Z"),
      task("db", "2026-11-30T14:59:00Z"),
      task("db", "2026-11-01T14:59:00Z", "done"),
    ],
    now,
  );
  expect(due.get("os")).toEqual({ days: 2, overdue: 1 });
  // Only past deadlines: a count, never a red D+59.
  expect(due.get("db")).toEqual({ overdue: 2 });
});
