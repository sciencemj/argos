import { expect, test } from "vitest";
import { quickPrompts } from "./ChatTab";

test("the recent LMS notices starter is offered only in course channels", () => {
  const labels = (kind: string) => quickPrompts(kind).map((p) => p.label);
  expect(labels("course")).toContain("최근 공지");
  expect(labels("project")).not.toContain("최근 공지");
  expect(labels("personal")).not.toContain("최근 공지");
  expect(labels("project")).toHaveLength(3);
});
