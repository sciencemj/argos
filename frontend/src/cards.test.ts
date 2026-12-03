import { beforeEach, expect, test } from "vitest";
import { actionName } from "./cards";

beforeEach(() => localStorage.setItem("argos-language", "ko"));

test("approval actions read as words; a tool call shows its tool", () => {
  expect(actionName("merge_channels")).toBe("채널 합치기");
  expect(actionName("delete_task")).toBe("할 일 삭제");
  expect(actionName("tool", "write_file")).toBe("write_file");
  expect(actionName("something_new")).toBe("something_new");
});
