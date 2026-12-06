import { expect, test } from "vitest";
import { errorText } from "./api";

test("errors read in Korean: by code first, then by status", () => {
  expect(errorText(409, { detail: "already undone", code: "undo_done" })).toBe(
    "이미 되돌린 기록이에요.",
  );
  expect(errorText(422, { detail: [{ msg: "Field required" }] })).toBe(
    "입력한 내용을 확인해 주세요.",
  );
  expect(errorText(404, undefined)).toBe(
    "찾을 수 없어요. 이미 지워졌을 수 있어요.",
  );
  expect(errorText(500, "Internal Server Error")).toBe(
    "요청을 처리하지 못했어요 (500).",
  );
});
