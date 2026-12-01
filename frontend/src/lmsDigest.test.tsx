import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { LmsDigest } from "./api";
import { LmsDigestBanner, scope } from "./lmsDigest";

const mocks = vi.hoisted(() => ({
  data: undefined as LmsDigest | undefined,
}));
vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  useLmsDigest: () => ({ data: mocks.data }),
}));

const items: LmsDigest["items"] = [
  {
    id: "n1",
    kind: "announcement",
    label: "공지",
    title: "중간고사 안내",
    url: "https://lms.example/a/1",
    date: "2026-11-28T03:00:00Z",
    due_at: null,
    summary: null,
  },
  {
    id: "t1",
    kind: "assignment",
    label: "과제",
    title: "과제 3",
    url: "",
    date: "2026-11-29T03:00:00Z",
    due_at: "2026-12-08T14:59:00Z",
    summary: null,
  },
];

const ready: LmsDigest = {
  channel_id: "c1",
  items,
  days: 7,
  recent_count: 2,
  digest: "- 12/10 중간고사 (101호)\n- 과제 3 12/8 마감",
  state: "ready",
  stale: false,
  generated_at: "2026-11-30T00:00:00Z",
};

function show() {
  return render(
    <MemoryRouter>
      <LmsDigestBanner channelId="c1" />
    </MemoryRouter>,
  );
}

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("argos-language", "ko");
  mocks.data = ready;
});

test("hidden when nothing recent or still loading", () => {
  mocks.data = { ...ready, items: [], digest: null, state: "empty" };
  const { container } = show();
  expect(container.innerHTML).toBe("");
  cleanup();
  mocks.data = undefined;
  expect(show().container.innerHTML).toBe("");
});

test("shows the digest bullets and a link to every notice", () => {
  show();
  expect(screen.getByRole("region", { name: "최근 LMS 요약" })).toBeTruthy();
  expect(screen.getByText("12/10 중간고사 (101호)")).toBeTruthy();
  expect(screen.getByText("과제 3 12/8 마감")).toBeTruthy();
  expect(screen.getByText("최근 LMS 요약")).toBeTruthy();
  expect(screen.getByText("최근 7일 · 2개")).toBeTruthy();
  expect(
    screen.getByRole("link", { name: "전체 알림 보기" }).getAttribute("href"),
  ).toBe("/c/c1/feed");
});

test("without a digest the items are listed with links and due dates", () => {
  mocks.data = { ...ready, digest: null, state: "unavailable" };
  show();
  expect(
    screen.getByRole("link", { name: "중간고사 안내" }).getAttribute("href"),
  ).toBe("https://lms.example/a/1");
  expect(screen.getByText("과제 3").tagName).toBe("SPAN");
  expect(screen.getByText("마감 12/8")).toBeTruthy();
  expect(screen.getByText("요약 모델이 없어 목록만 보여요")).toBeTruthy();
});

test("pending states say what is happening", () => {
  mocks.data = { ...ready, digest: null, state: "pending" };
  show();
  expect(screen.getByText("요약하는 중…")).toBeTruthy();
  cleanup();
  mocks.data = { ...ready, state: "pending", stale: true };
  show();
  expect(screen.getByText("새 알림을 반영하는 중…")).toBeTruthy();
  expect(screen.getByText("12/10 중간고사 (101호)")).toBeTruthy();
});

test("folding is remembered across courses", () => {
  show();
  fireEvent.click(screen.getByRole("button", { name: "접기" }));
  expect(screen.queryByText("12/10 중간고사 (101호)")).toBeNull();
  cleanup();
  show();
  expect(screen.queryByText("12/10 중간고사 (101호)")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "펼치기" }));
  expect(screen.getByText("12/10 중간고사 (101호)")).toBeTruthy();
});

test("dismissed until a new notice or digest arrives", () => {
  show();
  fireEvent.click(screen.getByRole("button", { name: "요약 닫기" }));
  expect(screen.queryByRole("region")).toBeNull();
  cleanup();
  show();
  expect(screen.queryByRole("region")).toBeNull();
  cleanup();
  mocks.data = {
    ...ready,
    items: [...items, { ...items[0], id: "n2", title: "휴강" }],
    generated_at: "2026-12-01T00:00:00Z",
  };
  show();
  expect(screen.getByRole("region", { name: "최근 LMS 요약" })).toBeTruthy();
});

test("English copy", () => {
  localStorage.setItem("argos-language", "en");
  mocks.data = { ...ready, digest: null, state: "failed" };
  show();
  expect(screen.getByText("Recent LMS")).toBeTruthy();
  expect(screen.getByText("Last 7 days · 2 items")).toBeTruthy();
  expect(screen.getByText("due 12/8")).toBeTruthy();
  expect(
    screen.getByText("Could not summarize. Trying again later"),
  ).toBeTruthy();
  expect(screen.getByRole("link", { name: "See all notices" })).toBeTruthy();
});

test("with AI summaries off only the list shows, and says why", () => {
  mocks.data = { ...ready, digest: null, state: "off" };
  show();
  expect(
    screen.getByText("AI 공지 요약이 꺼져 있어 목록만 보여요"),
  ).toBeTruthy();
  expect(screen.getByRole("link", { name: "중간고사 안내" })).toBeTruthy();
});

test("a quiet week says how many are older", () => {
  mocks.data = { ...ready, recent_count: 1 };
  show();
  expect(screen.getByText("최근 2개 · 7일 내 1개")).toBeTruthy();
});

test("scope wording for each case", () => {
  expect(scope({ ...ready, recent_count: 0 })).toBe("최근 2개 · 7일 내 0개");
  localStorage.setItem("argos-language", "en");
  expect(scope({ ...ready, recent_count: 1 })).toBe(
    "Latest 2 items · 1 in the last 7 days",
  );
  expect(scope({ ...ready, items: items.slice(0, 1), recent_count: 1 })).toBe(
    "Last 7 days · 1 item",
  );
});
