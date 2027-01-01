import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Automation, Connector } from "./api";
import { spaces } from "./fixtures";
import { pickOption } from "./test-select";
import { english, renderApp, stubApi } from "./test-utils";

afterEach(() => vi.unstubAllGlobals());

const at = "2026-12-06T08:00:00+00:00";
const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/approvals": [],
  "GET /api/v1/health": { status: "ok", version: "x" },
  "GET /api/v1/providers": [],
  "GET /api/v1/bots": [],
};

const bodies = async (requests: Request[], key: string) =>
  Promise.all(
    requests
      .filter((r) => `${r.method} ${new URL(r.url).pathname}` === key)
      .map((r) => r.clone().json()),
  );

const connector = (over: Partial<Connector>): Connector => ({
  key: "canvas",
  label: "Canvas LMS",
  enabled: false,
  interval_minutes: 60,
  settings: {},
  has_secret: false,
  running: false,
  status: { state: "never", counts: {}, courses: [], calendars: [] },
  ...over,
});

test("connectors show their state, keep the token out of view and map courses", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/connectors": [
      connector({
        enabled: true,
        has_secret: true,
        settings: { url: "https://lms.example.edu", course_spaces: {} },
        status: {
          state: "ok",
          last_sync_at: at,
          account: "학생",
          counts: { courses: 2, created: 1 },
          courses: [{ id: "101", name: "알고리즘 개론" }],
        },
      }),
      connector({
        key: "github",
        label: "GitHub",
        status: {
          state: "error",
          last_error: "토큰이 맞지 않거나 권한이 없어요",
        },
      }),
    ],
    "PATCH /api/v1/connectors/canvas": () => connector({}),
    "PATCH /api/v1/connectors/github": () => connector({ key: "github" }),
    "POST /api/v1/connectors/canvas/sync": { id: "j1" },
  });
  renderApp("/settings?tab=knowledge");
  const section = await screen.findByRole("region", { name: "외부 연결" });
  expect(await within(section).findByText("학생")).toBeInTheDocument();
  expect(
    within(section).getByText(/동기화됨 .* 과목 2 · 새로 1/),
  ).toBeVisible();
  expect(
    within(section).getByText(/오류: 토큰이 맞지 않거나 권한이 없어요/),
  ).toHaveClass("text-danger");
  expect(within(section).getByText("액세스 토큰 (저장됨)")).toBeVisible();

  await pickOption("알고리즘 개론 스페이스", "알고리즘");
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PATCH /api/v1/connectors/canvas")).toEqual([
      { settings: { course_spaces: { "101": "s-algo" } } },
    ]),
  );
  fireEvent.click(
    within(section).getAllByRole("button", { name: "지금 동기화" })[0],
  );
  await vi.waitFor(() =>
    expect(
      requests.some((r) => r.url.endsWith("/connectors/canvas/sync")),
    ).toBe(true),
  );

  // The GitHub token goes in once, as a password field, with the form's settings.
  const github = within(section).getByRole("form", { name: "GitHub" });
  const token = within(github).getByLabelText(/개인 액세스 토큰/);
  expect(token).toHaveAttribute("type", "password");
  fireEvent.change(token, { target: { value: "ghp_x" } });
  fireEvent.click(within(github).getByRole("button", { name: "저장" }));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PATCH /api/v1/connectors/github")).toEqual([
      { secret: "ghp_x" },
    ]),
  );
  await vi.waitFor(() => expect(token).toHaveValue(""));
});

const rule: Automation = {
  id: "r1",
  name: "평일 아침 정리",
  enabled: true,
  trigger_kind: "cron",
  cron_expr: "0 8 * * 1-5",
  event_filter: null,
  space_id: "s-personal",
  bot_id: null,
  prompt_template: "오늘 정리",
  require_approval: true,
  created_at: at,
  updated_at: at,
  next_run_at: "2026-12-07T23:00:00+00:00",
  last_run: null,
};

test("automations are created, toggled, run and deleted", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/automations": [rule],
    "POST /api/v1/automations": () => rule,
    "PATCH /api/v1/automations/r1": () => ({ ...rule, enabled: false }),
    "POST /api/v1/automations/r1/run": {
      id: "x",
      rule_id: "r1",
      trigger: "test",
      status: "error",
      run_id: null,
      message_id: null,
      error: "no_provider",
      created_at: at,
    },
    "DELETE /api/v1/automations/r1": () => new Response(null, { status: 204 }),
  });
  renderApp("/settings?tab=automation");
  const section = await screen.findByRole("region", { name: "자동화" });
  expect(await within(section).findByText("평일 아침 정리")).toBeVisible();
  expect(
    within(section).getByText(/반복 · 0 8 \* \* 1-5 · 다음/),
  ).toBeVisible();
  expect(within(section).getByText("바꾸기 전에 승인")).toBeVisible();

  fireEvent.click(within(section).getByLabelText("평일 아침 정리 켜기"));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PATCH /api/v1/automations/r1")).toEqual([
      { enabled: false },
    ]),
  );
  fireEvent.click(within(section).getByRole("button", { name: "지금 실행" }));
  expect(
    await within(section).findByText(/실패 \(no_provider\)/),
  ).toBeVisible();

  fireEvent.click(within(section).getByRole("button", { name: "새 자동화" }));
  const form = within(section).getByRole("form", { name: "새 자동화" });
  fireEvent.change(within(form).getByLabelText("이름"), {
    target: { value: "과제 알림" },
  });
  await pickOption("언제", "무언가 바뀌면");
  fireEvent.change(within(form).getByLabelText(/누가/), {
    target: { value: "connector:canvas" },
  });
  fireEvent.change(within(form).getByLabelText(/봇에게 보낼 말/), {
    target: { value: "{title} 계획 세워 줘" },
  });
  fireEvent.click(within(form).getByRole("button", { name: "만들기" }));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "POST /api/v1/automations")).toEqual([
      {
        name: "과제 알림",
        trigger_kind: "event",
        cron_expr: null,
        event_filter: {
          object_type: "task",
          kind: "created",
          actor: "connector:canvas",
        },
        space_id: "s-personal",
        bot_id: null,
        prompt_template: "{title} 계획 세워 줘",
        require_approval: true,
      },
    ]),
  );

  fireEvent.click(within(section).getByRole("button", { name: "지우기" }));
  const dialog = await screen.findByRole("dialog", {
    name: "자동화를 지울까요?",
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "지우기" }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "DELETE")).toBe(true),
  );
});

test("notifications: no Web Push in this page, channels toggle, a test is sent", async () => {
  const config = {
    push: false,
    mac: false,
    approvals: true,
    briefing_time: null,
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/notifications": {
      config,
      vapid_public_key: "BA",
      subscriptions: 1,
      mac_available: true,
    },
    "PUT /api/v1/notifications": (r: Request) => r.clone().json(),
    "POST /api/v1/notifications/test": { push: 1, failed: 0, mac: false },
  });
  renderApp("/settings?tab=automation");
  const section = await screen.findByRole("region", { name: "알림" });
  // jsdom has no PushManager, like the desktop app's web view.
  expect(
    await within(section).findByText(/이 화면에서는 웹 푸시를 쓸 수 없어요/),
  ).toBeVisible();
  fireEvent.click(within(section).getByLabelText("웹 푸시 (구독한 기기 1대)"));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PUT /api/v1/notifications")).toEqual([
      { ...config, push: true },
    ]),
  );
  fireEvent.click(
    within(section).getByRole("button", { name: "시험 알림 보내기" }),
  );
  expect(await within(section).findByText("푸시 1대")).toBeVisible();
});

test("backups are listed newest first and made on demand", async () => {
  const listed = {
    keep: 14,
    interval_hours: 24,
    last_error: null,
    backups: [
      { name: "argos-os-20261205-000000.db", size: 2_400_000, created_at: at },
      { name: "argos-os-20261206-000000.db", size: 2_500_000, created_at: at },
    ],
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/backups": listed,
    "POST /api/v1/backups": listed,
    "PUT /api/v1/backups/config": { ...listed, keep: 7 },
  });
  renderApp("/settings?tab=system");
  const section = await screen.findByRole("region", { name: "백업" });
  const names = await within(section).findAllByText(/^argos-os-/);
  expect(names.map((n) => n.textContent)).toEqual([
    "argos-os-20261206-000000.db",
    "argos-os-20261205-000000.db",
  ]);
  expect(within(section).getAllByText("2.5 MB")).toHaveLength(1);
  fireEvent.click(within(section).getByRole("button", { name: "지금 백업" }));
  await pickOption("남길 백업 수", "7개");
  await vi.waitFor(async () => {
    expect(requests.some((r) => r.method === "POST")).toBe(true);
    expect(await bodies(requests, "PUT /api/v1/backups/config")).toEqual([
      { keep: 7 },
    ]);
  });
});

test("the desktop quick window is the command bar alone", async () => {
  stubApi(base);
  renderApp("/quick");
  expect(
    await screen.findByRole("combobox", { name: "검색하거나 명령하기" }),
  ).toBeVisible();
  expect(screen.queryByRole("button", { name: "명령 창 닫기" })).toBeNull();
});

test("OS perception starts off, shows the shortcut token once and clears captures", async () => {
  const config = {
    clipboard_enabled: false,
    active_window_enabled: false,
    shortcuts_enabled: true,
    denylist: ["1Password", "com.apple.keychainaccess"],
    has_token: false,
    recent: [
      {
        at,
        blocked: false,
        redacted: ["api_key"],
        app: "Safari",
        bundle_id: "com.apple.Safari",
        title: "과제 안내",
        clipboard: "토큰 [REDACTED:api_key]",
      },
    ],
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/perception": config,
    "PUT /api/v1/perception": (r: Request) =>
      r
        .clone()
        .json()
        .then((b) => ({ ...config, ...b })),
    "POST /api/v1/perception/shortcut/token": { token: "tok-once" },
    "DELETE /api/v1/perception/recent": () =>
      new Response(null, { status: 204 }),
  });
  renderApp("/settings?tab=system");
  const section = await screen.findByRole("region", { name: "맥락 감지" });
  expect(await within(section).findByLabelText(/클립보드/)).not.toBeChecked();
  expect(within(section).getByText("토큰 [REDACTED:api_key]")).toBeVisible();
  expect(
    within(section).getByRole("button", { name: "지금 읽기" }),
  ).toBeDisabled();

  fireEvent.click(within(section).getByLabelText(/클립보드/));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PUT /api/v1/perception")).toEqual([
      {
        clipboard_enabled: true,
        active_window_enabled: false,
        shortcuts_enabled: true,
        denylist: ["1Password", "com.apple.keychainaccess"],
      },
    ]),
  );

  expect(within(section).queryByLabelText("새 단축어 토큰")).toBeNull();
  fireEvent.click(within(section).getByRole("button", { name: "토큰 만들기" }));
  expect(await within(section).findByLabelText("새 단축어 토큰")).toHaveValue(
    "tok-once",
  );
  expect(
    within(section).getByText(/Authorization: Bearer tok-once/),
  ).toBeVisible();

  fireEvent.click(
    within(section).getByRole("button", { name: "최근 감지한 맥락 지우기" }),
  );
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "DELETE")).toBe(true),
  );
});

test("an edit Argos can't send may stay as a new event", async () => {
  const row = {
    calendar: "Home",
    app_title: "앱",
    calendar_title: "폰",
    gone: false,
    version: "v",
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/connectors": [
      connector({
        key: "caldav",
        label: "iCloud 캘린더",
        enabled: true,
        status: { state: "ok", conflicts: 2 },
      }),
    ],
    "GET /api/v1/connectors/caldav/conflicts": [
      { ...row, id: "a", read_only: true },
      { ...row, id: "b", read_only: false },
    ],
    "POST /api/v1/connectors/caldav/conflicts": { done: 1, kept: 0 },
  });
  renderApp("/settings?tab=knowledge");
  expect(
    await screen.findByRole("button", { name: "앱 쪽 남기기" }),
  ).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "앱 쪽을 새 일정으로" }));
  await vi.waitFor(async () =>
    expect(
      await bodies(requests, "POST /api/v1/connectors/caldav/conflicts"),
    ).toEqual([{ keep: "app", rows: [{ id: "a", version: "v" }] }]),
  );
});

test("events gone from the calendar are kept until the user decides", async () => {
  const gone = (id: string) => ({
    id,
    calendar: "Home",
    app_title: `일정 ${id}`,
    calendar_title: "",
    gone: true,
    read_only: true,
    version: `v-${id}`,
  });
  const requests = stubApi({
    ...base,
    "GET /api/v1/connectors": [
      connector({
        key: "caldav",
        label: "iCloud 캘린더",
        enabled: true,
        status: { state: "ok", conflicts: 2, counts: { kept: 2 } },
      }),
    ],
    "GET /api/v1/connectors/caldav/conflicts": [gone("a"), gone("b")],
    "POST /api/v1/connectors/caldav/conflicts": { done: 1, kept: 1 },
  });
  renderApp("/settings?tab=knowledge");
  expect(await screen.findByText(/2개는 캘린더에서 사라졌어요/)).toBeVisible();
  expect(screen.getByText(/지우지 않고 둠 2/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "모두 지우기" }));
  // Once, for exactly the rows shown and as they were shown.
  expect(await screen.findByText(/1개는 그대로 뒀어요/)).toBeVisible();
  expect(
    await bodies(requests, "POST /api/v1/connectors/caldav/conflicts"),
  ).toEqual([
    {
      keep: "calendar",
      rows: [
        { id: "a", version: "v-a" },
        { id: "b", version: "v-b" },
      ],
    },
  ]);
});

test("connectors and automations count and tell what started a rule in English", async () => {
  const en = await english();
  en.stubApi({
    ...base,
    "GET /api/v1/connectors": [
      connector({
        key: "caldav",
        label: "iCloud Calendar",
        enabled: true,
        status: { state: "ok", conflicts: 1, counts: { created: 3, kept: 1 } },
      }),
    ],
    "GET /api/v1/connectors/caldav/conflicts": [
      {
        id: "a",
        calendar: "Home",
        app_title: "Dentist",
        calendar_title: "",
        gone: true,
        read_only: true,
        version: "v",
      },
    ],
    "POST /api/v1/connectors/caldav/conflicts": { done: 0, kept: 1 },
    "GET /api/v1/automations": [
      {
        ...rule,
        name: "Sort new tasks",
        trigger_kind: "event",
        cron_expr: null,
        event_filter: { object_type: "task", kind: "created" },
        next_run_at: null,
      },
    ],
  });
  const { router } = en.renderApp("/settings?tab=knowledge");
  expect(
    await screen.findByText(/^1 event is gone .* If it shows up/),
  ).toBeVisible();
  expect(screen.getByText("Synced · New: 3 · Kept here: 1")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  expect(await screen.findByText(/^Left 1 event as is\./)).toBeVisible();

  await act(() => router.navigate("/settings?tab=automation"));
  expect(await screen.findByText("On change · Tasks: created")).toBeVisible();
});
