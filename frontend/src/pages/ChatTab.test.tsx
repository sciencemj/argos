import { expect, test } from "vitest";
import { quickPrompts } from "./ChatTab";

test("the recent LMS notices starter is offered only in course channels", () => {
  const labels = (kind: string) => quickPrompts(kind).map((p) => p.label);
  expect(labels("course")).toContain("최근 공지");
  expect(labels("project")).not.toContain("최근 공지");
  expect(labels("personal")).not.toContain("최근 공지");
  expect(labels("project")).toHaveLength(3);
});

test("model ids read as names in the empty chat", async () => {
  const { modelName } = await import("../composerBar");
  expect(modelName("gemma4:e2b-mlx")).toBe("Gemma4 e2b");
  expect(modelName("qwen3:latest")).toBe("Qwen3");
  expect(modelName("library/llama3.2:3b")).toBe("Llama3.2 3b");
  expect(modelName("기본 모델")).toBe("기본 모델");
});

test("chat and feed tabs each say what they are for", async () => {
  const { CHAT_HINT, FEED_HINT } = await import("./ChannelPage");
  expect(CHAT_HINT).toContain("AI");
  expect(FEED_HINT).toContain("메모");
});
