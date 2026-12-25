import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { spaces } from "./fixtures";
import { english, renderApp, stubApi } from "./test-utils";

afterEach(() => {
  vi.unstubAllGlobals();
});

const legacy = {
  calendar: { username: "me@example.com" },
  lms: { url: "https://lms.example.com", user: "Me" },
  providers: [
    { id: "p1", name: "집 서버", kind: "ollama", model_id: "llama3" },
    { id: "p2", name: "Gemini", kind: "openai", model_id: null },
  ],
};

const next = () =>
  fireEvent.click(screen.getByRole("button", { name: "다음" }));
const heading = (name: string | RegExp) =>
  screen.findByRole("heading", { level: 1, name });

test("a first visit opens the setup and imports what was chosen from v0.3", async () => {
  let sent: unknown;
  stubApi({
    "GET /api/v1/setup": { done: false, legacy },
    "GET /api/v1/spaces": spaces,
    "POST /api/v1/setup/import": async (request: Request) => {
      sent = await request.json();
      return {
        results: [
          {
            item: "caldav",
            label: "iCloud 캘린더",
            ok: true,
            message: "가져왔어요",
          },
        ],
      };
    },
  });
  renderApp("/today");
  await heading("Argos 0.4에 오신 걸 환영해요");
  fireEvent.click(screen.getByRole("button", { name: "시작하기" }));
  await heading("쓰던 설정 가져오기");
  // A connection without a known model is left out until one is written.
  expect(screen.getByRole("checkbox", { name: /Gemini/ })).not.toBeChecked();
  fireEvent.click(screen.getByRole("checkbox", { name: /학교 LMS/ }));
  fireEvent.click(screen.getByRole("button", { name: "선택한 항목 가져오기" }));
  expect(await screen.findByText("가져왔어요")).toBeInTheDocument();
  expect(sent).toEqual({
    calendar: true,
    lms: false,
    providers: [{ id: "p1", model_id: "llama3" }],
  });
  next();
  await heading("모델 연결");
});

test("skips the import for a new install and finishes on the today page", async () => {
  let done = false;
  stubApi({
    "GET /api/v1/setup": () => ({ done, legacy: null }),
    "PUT /api/v1/setup": () => {
      done = true;
      return { done, legacy: null };
    },
    "GET /api/v1/spaces": spaces,
  });
  renderApp("/setup");
  fireEvent.click(await screen.findByRole("button", { name: "시작하기" }));
  await heading("모델 연결");
  next();
  await heading("첫 스페이스");
  next();
  await heading("캘린더 · LMS");
  next();
  await heading("알림");
  next();
  await heading("준비 끝");
  fireEvent.click(screen.getByRole("button", { name: "Argos 열기" }));
  await vi.waitFor(() => expect(done).toBe(true));
  await vi.waitFor(() =>
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument(),
  );
  expect(screen.queryByRole("heading", { name: "준비 끝" })).toBeNull();
});

test("removes repeated deadlines only after a confirmation", async () => {
  let sent: unknown;
  stubApi({
    "GET /api/v1/setup": { done: true, legacy },
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/setup/duplicates": [
      {
        href: "h1",
        title: "과제 1",
        due_at: "2026-12-30T09:00:00Z",
        calendar: "Argos",
      },
    ],
    "POST /api/v1/setup/duplicates/delete": async (request: Request) => {
      sent = await request.json();
      return { deleted: 0, kept: 1 };
    },
  });
  renderApp("/setup?step=cleanup");
  await heading("겹치는 마감 정리");
  fireEvent.click(await screen.findByRole("button", { name: "1개 지우기" }));
  expect(sent).toBeUndefined();
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "지우기" }),
  );
  await vi.waitFor(() => expect(sent).toEqual({ hrefs: ["h1"] }));
  expect(await screen.findByText(/1개는 그사이 바뀌어서/)).toBeVisible();
});

test("the first step offers the other language, and reads in it", async () => {
  const en = await english();
  en.stubApi({
    "GET /api/v1/setup": { done: false, legacy: null },
    "GET /api/v1/spaces": spaces,
  });
  en.renderApp("/setup");
  await heading("Welcome to Argos 0.4");
  const choice = within(screen.getByRole("group", { name: "언어 · Language" }));
  expect(choice.getByRole("button", { name: "English" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(choice.getByRole("button", { name: "한국어" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Get started" }));
  await heading("Connect a model");
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  await heading("Your first space");
  expect(screen.getByRole("textbox", { name: "Space name" })).toHaveAttribute(
    "placeholder",
    "e.g. Algorithms",
  );
});
