import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { ChatMessage, DraftComment, DraftDetail } from "./api";
import { paragraphs } from "./DraftPanel";
import { chat, spaces } from "./fixtures";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => vi.unstubAllGlobals());

const at = "2026-12-12T08:00:00+00:00";
const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/approvals": [],
  "GET /api/v1/providers": [],
  "GET /api/v1/runs": [],
};

const reply: ChatMessage = {
  ...chat[1],
  id: "m9",
  run_id: null,
  body: "# 보고서 초안\n\n첫 문단입니다.\n\n둘째 문단이 너무 깁니다.",
};

function draft(fields: Partial<DraftDetail> = {}): DraftDetail {
  return {
    id: "d1",
    space_id: "s-algo",
    title: "보고서 초안",
    content: reply.body,
    revision: 1,
    source_step_id: null,
    source_message_id: "m9",
    task_id: null,
    created_at: at,
    updated_at: at,
    comments: [],
    ...fields,
  };
}

const proposal: DraftComment = {
  id: "c1",
  draft_id: "d1",
  revision: 1,
  paragraph_index: 2,
  quote: "둘째 문단이 너무 깁니다.",
  body: "더 짧게",
  status: "open",
  proposed_text: "짧은 둘째 문단",
  created_at: at,
  updated_at: at,
};

test("splits paragraphs like the server, keeping fenced code whole", () => {
  expect(
    paragraphs("# 제목\n\n첫\n이어짐\n\n```py\nx = 1\n\ny = 2\n```\n\n\n끝"),
  ).toEqual(["# 제목", "첫\n이어짐", "```py\nx = 1\n\ny = 2\n```", "끝"]);
});

test("opens a reply as a draft beside the chat and sends a paragraph comment", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [chat[0], reply],
    "POST /api/v1/spaces/s-algo/drafts": draft(),
    "GET /api/v1/drafts/d1": draft(),
    "POST /api/v1/drafts/d1/comments": { ...proposal, proposed_text: null },
  });
  const { router } = renderApp("/s/s-algo");
  fireEvent.click(await screen.findByText("초안 열기 · 나란히 보기"));
  const panel = await screen.findByRole("complementary", { name: "초안 패널" });
  expect(router.state.location.search).toBe("?draft=d1");
  // Side by side: the chat stays on the left of the same split.
  const split = screen.getByTestId("draft-split");
  expect(
    within(split).getByRole("region", { name: "대화" }),
  ).toBeInTheDocument();
  expect(split).toContainElement(panel);
  const opened = requests.find((r) => r.method === "POST");
  expect(await opened?.json()).toEqual({
    title: "보고서 초안",
    source_message_id: "m9",
  });

  fireEvent.click(
    await within(panel).findByRole("button", {
      name: "3번째 문단에 수정 요청",
    }),
  );
  fireEvent.change(within(panel).getByLabelText("수정 요청"), {
    target: { value: "더 짧게" },
  });
  fireEvent.click(within(panel).getByText("대화로 수정 요청"));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.endsWith("/drafts/d1/comments"))).toBe(
      true,
    ),
  );
  const sent = requests.find((r) => r.url.endsWith("/drafts/d1/comments"));
  expect(await sent?.json()).toEqual({
    revision: 1,
    paragraph_index: 2,
    body: "더 짧게",
  });

  // On a phone: one of the two at a time.
  fireEvent.click(screen.getByRole("tab", { name: "대화" }));
  expect(panel.className).toContain("max-md:hidden");
});

test("shows a proposal as a diff, applies it on the revision shown and reports a conflict", async () => {
  let conflict = true;
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/drafts/d1": () => draft({ comments: [proposal] }),
    "PATCH /api/v1/drafts/d1/comments/c1": () => {
      if (!conflict)
        return draft({
          revision: 2,
          content: "# 보고서 초안\n\n첫 문단입니다.\n\n짧은 둘째 문단",
          comments: [{ ...proposal, status: "applied" }],
        });
      conflict = false;
      return Response.json(
        { detail: "the draft is at revision 2", code: "draft_conflict" },
        { status: 409 },
      );
    },
  });
  renderApp("/s/s-algo?draft=d1");
  const diff = await screen.findByTestId("draft-diff");
  expect(diff.querySelector("del")).toHaveTextContent(
    "둘째 문단이 너무 깁니다.",
  );
  expect(diff.querySelector("ins")).toHaveTextContent("짧은 둘째 문단");

  fireEvent.click(screen.getByRole("button", { name: "적용" }));
  expect(
    await screen.findByText(/초안이 그사이 바뀌었어요/),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "적용" }));
  await vi.waitFor(() =>
    expect(requests.filter((r) => r.method === "PATCH").length).toBe(2),
  );
  const patches = requests.filter((r) => r.method === "PATCH");
  expect(await patches[1].json()).toEqual({
    status: "applied",
    expected_revision: 1,
  });
});

test("saves a manual edit with the revision it started from", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/messages": [],
    "GET /api/v1/drafts/d1": draft(),
    "PATCH /api/v1/drafts/d1": draft({ revision: 2, content: "새 글" }),
  });
  renderApp("/s/s-algo?draft=d1");
  fireEvent.click(await screen.findByRole("button", { name: "직접 고치기" }));
  fireEvent.change(screen.getByLabelText("초안 내용"), {
    target: { value: "새 글" },
  });
  fireEvent.click(screen.getByRole("button", { name: "저장" }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "PATCH")).toBe(true),
  );
  const patch = requests.find((r) => r.method === "PATCH");
  expect(await patch?.json()).toEqual({
    expected_revision: 1,
    content: "새 글",
  });
});
