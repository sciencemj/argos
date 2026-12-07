import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import {
  budget,
  cloudProvider,
  localProvider,
  spaces,
  usage,
} from "../fixtures";
import { pickOption } from "../test-select";
import { renderApp, stubApi } from "../test-utils";

afterEach(() => vi.unstubAllGlobals());

const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/approvals": [],
  "GET /api/v1/health": { status: "ok", version: "x" },
  "GET /api/v1/providers": [cloudProvider, localProvider],
  "GET /api/v1/router": { adapter: "tev", tiers: {} },
  "GET /api/v1/budgets": [budget],
  "GET /api/v1/budgets/usage": usage,
};

const bodies = async (requests: Request[], key: string) =>
  Promise.all(
    requests
      .filter((r) => `${r.method} ${new URL(r.url).pathname}` === key)
      .map((r) => r.clone().json()),
  );

test("lists providers with locality badges and adds one", async () => {
  const requests = stubApi({
    ...base,
    "POST /api/v1/providers": cloudProvider,
  });
  renderApp("/settings");
  const providers = await screen.findByRole("region", { name: "모델 연결" });
  expect(await within(providers).findByText("Claude")).toBeInTheDocument();
  expect(within(providers).getByText("클라우드")).toHaveClass("text-warn");
  expect(within(providers).getByText("이 기기")).toHaveClass("text-text-2");

  fireEvent.click(within(providers).getByRole("button", { name: "추가하기" }));
  const dialog = await screen.findByRole("dialog", { name: "모델 연결 추가" });
  await pickOption("종류", "Anthropic");
  fireEvent.change(within(dialog).getByLabelText("모델"), {
    target: { value: "claude-opus-5-5" },
  });
  fireEvent.change(within(dialog).getByLabelText(/API 키/), {
    target: { value: "sk-1" },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "추가하기" }));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "POST /api/v1/providers")).toEqual([
      expect.objectContaining({
        kind: "anthropic",
        model_id: "claude-opus-5-5",
        api_key: "sk-1",
        name: "Anthropic claude-opus-5-5",
      }),
    ]),
  );
});

test("switches the router and maps a tier", async () => {
  const requests = stubApi({
    ...base,
    "PUT /api/v1/router": (r: Request) => r.clone().json(),
  });
  renderApp("/settings");
  const router = await screen.findByRole("region", { name: "라우터" });
  expect(
    within(router).getByRole("button", { name: "Tev1 기본" }),
  ).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(within(router).getByRole("button", { name: "규칙 기반" }));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PUT /api/v1/router")).toEqual([
      expect.objectContaining({ adapter: "rule" }),
    ]),
  );
  await pickOption("고성능 클라우드", "Claude");
  await vi.waitFor(async () =>
    expect((await bodies(requests, "PUT /api/v1/router"))[1].tiers).toEqual({
      strong_cloud: { provider_id: "p-cloud" },
    }),
  );
});

test("shows budget usage and saves limits", async () => {
  const requests = stubApi({ ...base, "PATCH /api/v1/budgets": budget });
  renderApp("/settings");
  const section = await screen.findByRole("region", { name: "예산과 자원" });
  expect(
    await within(section).findByText("오늘 토큰 250 / 1,000"),
  ).toBeInTheDocument();
  expect(within(section).getByText("25%")).toBeInTheDocument();
  fireEvent.change(
    within(section).getByLabelText("한 달 클라우드 비용 한도 ($)"),
    {
      target: { value: "20" },
    },
  );
  fireEvent.click(within(section).getByRole("button", { name: "예산 저장" }));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PATCH /api/v1/budgets")).toEqual([
      expect.objectContaining({
        scope: "global",
        daily_token_limit: 1000,
        monthly_cost_usd_limit: 20,
        idle_unload_minutes: null,
      }),
    ]),
  );
});

test("settings come in four tabs; the tab lives in the address", async () => {
  stubApi(base);
  const { router } = renderApp("/settings");
  const tabs = await screen.findAllByRole("tab");
  expect(tabs.map((t) => t.textContent)).toEqual([
    "모델 · 라우터",
    "지식 · 커넥터",
    "자동화 · 알림",
    "시스템",
  ]);
  expect(tabs[0]).toHaveAttribute("aria-selected", "true");
  expect(
    await screen.findByRole("region", { name: "모델 연결" }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "화면 테마" })).toBeNull();

  fireEvent.click(screen.getByRole("tab", { name: "시스템" }));
  expect(router.state.location.search).toBe("?tab=system");
  expect(screen.getByRole("group", { name: "화면 테마" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "모델 연결" })).toBeNull();
});
