import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { MlxModel, VoiceModel } from "../api";
import { handleBrowser } from "../browserStore";
import {
  budget,
  cloudProvider,
  localProvider,
  spaces,
  usage,
} from "../fixtures";
import { handleMessage } from "../realtime";
import { pickOption } from "../test-select";
import { english, renderApp, stubApi } from "../test-utils";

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

const model = (id: string, label = id) => ({
  id,
  label,
  locality: "cloud" as const,
  efforts: [],
});

/** Opens a model menu in `dialog` and picks the row named `option`. */
async function pickModel(name: string, option: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
  fireEvent.click(await screen.findByRole("option", { name: option }));
}

async function addConnection() {
  const providers = await screen.findByRole("region", { name: "모델 연결" });
  fireEvent.click(within(providers).getByRole("button", { name: "추가하기" }));
  return within(await screen.findByRole("dialog", { name: "모델 연결 추가" }));
}

test("a connection lists its models and only the default is picked", async () => {
  const requests = stubApi({
    ...base,
    "POST /api/v1/providers/models": {
      models: [
        model("claude-opus-5-5", "Claude Opus 5.5"),
        model("claude-haiku-5-5", "Claude Haiku 5.5"),
      ],
      complete: true,
      error: null,
    },
    "POST /api/v1/providers": cloudProvider,
  });
  renderApp("/settings");
  const providers = await screen.findByRole("region", { name: "모델 연결" });
  expect(await within(providers).findByText("Claude")).toBeInTheDocument();
  expect(within(providers).getByText("클라우드")).toHaveClass("text-warn");
  expect(within(providers).getByText("이 기기")).toHaveClass("text-text-2");

  const dialog = await addConnection();
  await pickOption("종류", "Anthropic");
  const add = dialog.getByRole("button", { name: "추가하기" });
  expect(add).toBeDisabled(); // no default model yet
  fireEvent.change(dialog.getByLabelText(/API 키/), {
    target: { value: "sk-1" },
  });
  fireEvent.click(dialog.getByRole("button", { name: "모델 불러오기" }));
  expect(await dialog.findByText(/모델 2개를 찾았어요/)).toBeInTheDocument();
  await pickModel("기본 모델", /Claude Haiku/);
  // A price of one model, not of the whole connection.
  await pickModel("가격을 적을 모델", /Claude Opus/);
  fireEvent.change(dialog.getByLabelText(/입력 가격/), {
    target: { value: "5" },
  });
  fireEvent.click(add);
  await vi.waitFor(async () =>
    expect(await bodies(requests, "POST /api/v1/providers")).toEqual([
      expect.objectContaining({
        kind: "anthropic",
        model_id: "claude-haiku-5-5",
        api_key: "sk-1",
        name: "Anthropic",
        config_json: { prices: { "claude-opus-5-5": { input: 5 } } },
      }),
    ]),
  );
  expect(
    (await bodies(requests, "POST /api/v1/providers/models")).at(-1),
  ).toEqual(expect.objectContaining({ kind: "anthropic", api_key: "sk-1" }));
});

test("a list that fails says why and takes a typed model", async () => {
  const requests = stubApi({
    ...base,
    "POST /api/v1/providers/models": () =>
      Response.json({ detail: "x", code: "models_auth" }, { status: 422 }),
    "POST /api/v1/providers": cloudProvider,
  });
  renderApp("/settings");
  const dialog = await addConnection();
  await pickOption("종류", "OpenAI");
  fireEvent.click(dialog.getByRole("button", { name: "모델 불러오기" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent(/API 키가 맞지/);
  fireEvent.click(dialog.getByRole("button", { name: "기본 모델" }));
  const search = dialog.getByRole("combobox", { name: "기본 모델 검색" });
  fireEvent.change(search, { target: { value: "my-model" } });
  fireEvent.keyDown(search, { key: "Enter" });
  fireEvent.click(dialog.getByRole("button", { name: "추가하기" }));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "POST /api/v1/providers")).toEqual([
      expect.objectContaining({ kind: "openai", model_id: "my-model" }),
    ]),
  );
});

test("Strata's one loaded model is picked by itself", async () => {
  const requests = stubApi({
    ...base,
    "POST /api/v1/providers/models": {
      models: [model("Inkling-2-Mini")],
      complete: true,
      error: null,
    },
    "POST /api/v1/providers": localProvider,
  });
  renderApp("/settings");
  const dialog = await addConnection();
  await pickOption("종류", "Strata");
  await vi.waitFor(() =>
    expect(dialog.getByRole("button", { name: "기본 모델" })).toHaveTextContent(
      "Inkling-2-Mini",
    ),
  );
  fireEvent.click(dialog.getByRole("button", { name: "추가하기" }));
  await vi.waitFor(async () =>
    expect(await bodies(requests, "POST /api/v1/providers")).toEqual([
      expect.objectContaining({
        kind: "strata",
        model_id: "Inkling-2-Mini",
        base_url: null,
        config_json: { reasoning_effort: "low" },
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

test("settings open on the tab seen last; an address with a tab wins", async () => {
  stubApi(base);
  const { router } = renderApp("/settings?tab=system");
  const chosen = () => screen.getByRole("tab", { selected: true }).textContent;
  await screen.findAllByRole("tab");
  await act(() => router.navigate("/today"));
  expect(document.title).toBe("오늘 · Argos");
  await act(() => router.navigate("/settings"));
  expect(chosen()).toBe("시스템");
  expect(document.title).toBe("설정 · Argos");
  await act(() => router.navigate("/settings?tab=models"));
  expect(chosen()).toBe("모델 · 라우터");
  await act(() => router.navigate("/settings"));
  expect(chosen()).toBe("모델 · 라우터");
});

test("arrow keys, Home and End move between tabs; only the chosen one is a Tab stop", async () => {
  stubApi(base);
  renderApp("/settings?tab=models");
  const tabs = await screen.findAllByRole("tab");
  const press = (key: string, more = {}) =>
    fireEvent.keyDown(document.activeElement as Element, { key, ...more });
  const chosen = (at: number) => {
    expect(tabs[at]).toHaveFocus();
    expect(tabs.map((t) => t.tabIndex)).toEqual(
      tabs.map((_, i) => (i === at ? 0 : -1)),
    );
    expect(screen.getByRole("tabpanel")).toHaveAccessibleName(
      tabs[at].textContent ?? "",
    );
  };
  tabs[0].focus();
  press("ArrowRight");
  chosen(1);
  press("End");
  chosen(3);
  press("ArrowRight");
  chosen(0);
  press("ArrowLeft");
  chosen(3);
  press("Home");
  chosen(0);
  press("ArrowRight", { metaKey: true }); // the browser's own shortcut
  chosen(0);
  expect(tabs[0]).toHaveAttribute(
    "aria-controls",
    screen.getByRole("tabpanel").id,
  );
});

test("every settings card has a title of the same style, and none is a fieldset", async () => {
  stubApi(base);
  renderApp("/settings");
  for (const tab of await screen.findAllByRole("tab")) {
    fireEvent.click(tab);
    const cards = [
      ...document.querySelectorAll("main .rounded-3xl:not(dialog)"),
    ];
    expect(cards.length).toBeGreaterThan(0);
    for (const card of cards) {
      expect(card.tagName).toBe("SECTION"); // WebKit draws a legend on the border
      const title = card.querySelector("h2");
      expect(title).toHaveClass("text-[15px]", "font-medium", "text-ink");
      expect(card).toHaveAttribute("aria-labelledby", title?.id);
    }
  }
});

test("in-app MLX models download, go to use in one click and delete after a confirm", async () => {
  const model = (over: Partial<MlxModel>): MlxModel => ({
    key: "qwen3.5-2b",
    label: "Qwen3.5-2B",
    repo: "mlx-community/Qwen3.5-2B-4bit",
    role: "chat",
    size: 1_749_079_691,
    fit: "ok",
    family: "",
    variant: "",
    quality: "",
    verified: true,
    recommended: false,
    vision: false,
    license: "Apache-2.0",
    note: "한국어 대화",
    state: "ready",
    in_use: false,
    provider_id: null,
    job_id: null,
    extra_size: 0,
    peak_memory: 0,
    ...over,
  });
  const catalog = {
    unavailable: null,
    models: [
      model({}),
      model({ key: "tev1-0.8b", label: "Tev1-0.8B", role: "router" }),
      model({
        key: "tev1-4b",
        label: "Tev1-4B",
        role: "router",
        state: "downloading",
        job_id: "j9",
      }),
      model({ key: "gone", label: "Other", state: "absent" }),
    ],
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/jobs": [
      { id: "j9", kind: "download", status: "running", log: ["받는 중 40%"] },
    ],
    "GET /api/v1/mlx/models": catalog,
    "POST /api/v1/mlx/models/tev1-0.8b/use": catalog,
    "POST /api/v1/mlx/models/gone/download": catalog,
    "DELETE /api/v1/mlx/models/qwen3.5-2b": catalog,
  });
  renderApp("/settings");
  const section = await screen.findByRole("region", { name: "앱 안 MLX 모델" });
  const row = async (name: string) =>
    (await within(section).findByText(name)).closest("li") as HTMLElement;

  const tev = await row("Tev1-0.8B");
  expect(within(tev).getByText("라우터")).toBeInTheDocument();
  expect(within(tev).getByText("설치됨")).toBeInTheDocument();
  fireEvent.click(within(tev).getByRole("button", { name: "라우터로 사용" }));
  await vi.waitFor(() =>
    expect(
      requests.some((r) => r.url.endsWith("/mlx/models/tev1-0.8b/use")),
    ).toBe(true),
  );

  expect(
    await within(await row("Tev1-4B")).findByText("받는 중 · 받는 중 40%"),
  ).toBeInTheDocument();
  fireEvent.click(
    within(await row("Other")).getByRole("button", { name: "받기" }),
  );
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.endsWith("/gone/download"))).toBe(true),
  );

  const qwen = await row("Qwen3.5-2B");
  expect(within(qwen).getByText("대화")).toBeInTheDocument();
  expect(
    within(qwen).getByRole("button", { name: "기본 모델로 사용" }),
  ).toBeInTheDocument();
  fireEvent.click(within(qwen).getByRole("button", { name: "지우기" }));
  const confirm = await screen.findByRole("dialog", {
    name: "Qwen3.5-2B 모델을 지울까요?",
  });
  expect(requests.some((r) => r.method === "DELETE")).toBe(false);
  const asked = (path: string) =>
    requests.filter((r) => r.method === "GET" && r.url.endsWith(path)).length;
  const before = asked("/mlx/location");
  fireEvent.click(within(confirm).getByRole("button", { name: "지우기" }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "DELETE")).toBe(true),
  );
  // The location's size is read again (so is the cleanup list, when open).
  await vi.waitFor(() =>
    expect(asked("/mlx/location")).toBeGreaterThan(before),
  );
});

test("a model's quantizations share a row: the picker shows the recommended one first", async () => {
  const variant = (key: string, over: Partial<MlxModel>): MlxModel => ({
    key,
    label: key,
    repo: `r/${key}`,
    role: "chat",
    size: 7e9,
    fit: "ok",
    family: "Gemma 4 12B",
    variant: "4비트",
    quality: "가장 작은 판",
    verified: true,
    vision: false,
    recommended: false,
    license: "Apache-2.0",
    note: "가장 똑똑하지만 커요",
    state: "absent",
    in_use: false,
    provider_id: null,
    job_id: null,
    extra_size: 0,
    peak_memory: 0,
    ...over,
  });
  const requests = stubApi({
    ...base,
    "GET /api/v1/mlx/models": {
      unavailable: null,
      models: [
        variant("g4", {}),
        variant("g-qat", {
          variant: "QAT 4비트",
          size: 9e9,
          recommended: true,
          vision: true,
        }),
        variant("g8", {
          variant: "8비트",
          size: 12.7e9,
          fit: "tight",
          quality: "원본에 가까운 품질",
          verified: false,
        }),
      ],
    },
    "POST /api/v1/mlx/models/g8/download": { unavailable: null, models: [] },
  });
  renderApp("/settings");
  const section = await screen.findByRole("region", { name: "앱 안 MLX 모델" });
  const rows = await within(section).findAllByText("Gemma 4 12B");
  expect(rows).toHaveLength(1);
  const row = rows[0].closest("li") as HTMLElement;
  expect(within(row).getByText("추천")).toBeInTheDocument();
  expect(within(row).getByText(/QAT 4비트: 가장 작은 판/)).toBeInTheDocument();
  expect(within(row).getByText("비전")).toHaveAttribute(
    "title",
    "사진과 화면을 볼 수 있어요",
  );
  await pickOption("Gemma 4 12B 양자화", "8비트");
  expect(within(row).queryByText("비전")).toBeNull(); // each variant's own files
  expect(
    within(row).getByText(/아직 직접 돌려 보지 않았어요/),
  ).toBeInTheDocument();
  expect(within(row).getByText("이 Mac에는 빠듯해요")).toBeInTheDocument();
  fireEvent.click(within(row).getByRole("button", { name: "받기" }));
  await vi.waitFor(() =>
    expect(
      requests.some((r) => r.url.endsWith("/mlx/models/g8/download")),
    ).toBe(true),
  );
});

test("a model in use cannot be deleted; without MLX the section says why", async () => {
  stubApi({
    ...base,
    "GET /api/v1/mlx/models": {
      unavailable: "mlx_missing",
      models: [
        {
          key: "qwen3.5-2b",
          label: "Qwen3.5-2B",
          repo: "r",
          role: "chat",
          size: 1,
          license: "Apache-2.0",
          note: "n",
          state: "ready",
          in_use: true,
          provider_id: "p1",
          job_id: null,
        },
        {
          key: "tev1-0.8b",
          label: "Tev1-0.8B",
          repo: "r2",
          role: "router",
          size: 1,
          license: "x",
          note: "n",
          state: "absent",
          in_use: false,
          provider_id: null,
          job_id: null,
        },
      ],
    },
  });
  renderApp("/settings");
  const section = await screen.findByRole("region", { name: "앱 안 MLX 모델" });
  expect(await within(section).findByRole("note")).toHaveTextContent("mlx-lm");
  const qwen = within(section)
    .getByText("Qwen3.5-2B")
    .closest("li") as HTMLElement;
  expect(within(qwen).getByText("사용 중")).toBeInTheDocument();
  expect(within(qwen).queryByRole("button", { name: "지우기" })).toBeNull();
  const tev = within(section)
    .getByText("Tev1-0.8B")
    .closest("li") as HTMLElement;
  expect(within(tev).getByRole("button", { name: "받기" })).toBeDisabled();
});

test("speech models download, are put to use, and cleanup is a toggle", async () => {
  const voiceModel = (over: Partial<VoiceModel>): VoiceModel => ({
    key: "whisper-large-v3-turbo-4bit",
    label: "Whisper large-v3-turbo",
    repo: "mlx-community/whisper-large-v3-turbo-4bit",
    size: 464_280_053,
    license: "Apache-2.0",
    note: "한국어·한영 혼용 정확도가 가장 좋아요 (추천)",
    state: "ready",
    job_id: null,
    ...over,
  });
  const voice = {
    model: null,
    polish_enabled: true,
    unavailable: null,
    models: [
      voiceModel({}),
      voiceModel({
        key: "sensevoice-small",
        label: "SenseVoice Small",
        state: "absent",
      }),
      voiceModel({
        key: "qwen3-asr-0.6b-4bit",
        label: "Qwen3-ASR-0.6B",
        state: "in_use",
      }),
    ],
  };
  const requests = stubApi({
    ...base,
    "GET /api/v1/voice/settings": voice,
    "PUT /api/v1/voice/settings": voice,
    "POST /api/v1/voice/models/sensevoice-small/download": voice,
  });
  renderApp("/settings");
  const section = await screen.findByRole("region", {
    name: "음성 인식 (로컬 MLX)",
  });
  const row = async (name: string) =>
    (await within(section).findByText(name)).closest("li") as HTMLElement;

  fireEvent.click(
    within(await row("SenseVoice Small")).getByRole("button", { name: "받기" }),
  );
  await vi.waitFor(() =>
    expect(
      requests.some((r) => r.url.endsWith("/sensevoice-small/download")),
    ).toBe(true),
  );
  expect(
    within(await row("Qwen3-ASR-0.6B")).getByText("사용 중"),
  ).toBeInTheDocument();
  fireEvent.click(
    within(await row("Whisper large-v3-turbo")).getByRole("button", {
      name: "사용",
    }),
  );
  const toggle = within(section).getByRole("checkbox", {
    name: "음성 받아쓰기 자동 정리 (Typeless 방식 · 로컬 LLM)",
  });
  expect(toggle).toBeChecked();
  fireEvent.click(toggle);
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PUT /api/v1/voice/settings")).toEqual([
      { model: "whisper-large-v3-turbo-4bit", polish_enabled: true },
      { model: null, polish_enabled: false },
    ]),
  );
});

test("an unused in-app model is unloaded after a chosen time, or now", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/mlx/models": { unavailable: null, models: [] },
    "GET /api/v1/mlx/settings": { answer_tokens: 8192 },
    "GET /api/v1/mlx/memory": {
      model: "Qwen3.5-2B",
      bytes: 1_300_000_000,
      busy: false,
    },
    "POST /api/v1/mlx/unload": { model: null, bytes: 0, busy: false },
    "PATCH /api/v1/budgets": budget,
  });
  renderApp("/settings");
  const section = await screen.findByRole("region", { name: "앱 안 MLX 모델" });
  expect(
    await within(section).findByText(/Qwen3.5-2B · 1.3 GB/),
  ).toBeInTheDocument();
  // Never set: five minutes.
  expect(
    await within(section).findByRole("button", {
      name: "안 쓰는 모델 내리기",
    }),
  ).toHaveTextContent("5분");
  await pickOption("안 쓰는 모델 내리기", "끄지 않음");
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PATCH /api/v1/budgets")).toEqual([
      { scope: "global", idle_unload_minutes: -1 },
    ]),
  );
  fireEvent.click(within(section).getByRole("button", { name: "지금 내리기" }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.endsWith("/mlx/unload"))).toBe(true),
  );
  // Once only: no longer among the budgets.
  expect(screen.queryByLabelText(/앱 안 모델 내리기/)).toBeNull();
});

test("the in-app answer limit is saved for in-app models only", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/mlx/models": { unavailable: null, models: [] },
    "GET /api/v1/mlx/settings": { answer_tokens: 8192 },
    "PATCH /api/v1/mlx/settings": { answer_tokens: 4096 },
  });
  renderApp("/settings");
  const section = await screen.findByRole("region", { name: "앱 안 MLX 모델" });
  const input = await within(section).findByRole("spinbutton", {
    name: "답 길이 한도 (토큰)",
  });
  expect(input).toHaveValue(8192);
  expect(input).toHaveAttribute("min", "1024");
  expect(input).toHaveAttribute("max", "32768");
  expect(
    within(section).getByText(/앱 안 MLX 모델에만 적용돼요/),
  ).toBeInTheDocument();
  fireEvent.change(input, { target: { value: "4096" } });
  fireEvent.click(within(section).getByRole("button", { name: "저장" }));
  expect(
    await within(section).findByText("저장했어요. 다음 답부터 적용돼요."),
  ).toBeInTheDocument();
  expect(await bodies(requests, "PATCH /api/v1/mlx/settings")).toEqual([
    { answer_tokens: 4096 },
  ]);
});

test("Qwen4's length and memory are chosen in its row, also before the download", async () => {
  const qwen4 = {
    ...{ key: "qwen4-35b", label: "Qwen4-35B-A3B", repo: "org/qwen4" },
    ...{ role: "chat", size: 32.7e9, fit: "tight", license: "Apache-2.0" },
    ...{ family: "Qwen4-35B-A3B", variant: "4비트", quality: "큰 모델" },
    ...{ note: "큰 모델", verified: true, recommended: true, vision: true },
    ...{ state: "absent", in_use: false, provider_id: null, job_id: null },
    ...{ extra_size: 0, peak_memory: 8.8e9 },
  };
  const other = {
    ...{ ...qwen4, key: "small", label: "Small", family: "Small", fit: "ok" },
    ...{ repo: "org/small", peak_memory: 0 },
  };
  const listed = { unavailable: null as string | null };
  const settings = { qwen4_context: 32000, qwen4_pool: "4.5" };
  const requests = stubApi({
    ...base,
    "GET /api/v1/mlx/models": () => ({ ...listed, models: [qwen4, other] }),
    "GET /api/v1/mlx/settings": () => settings,
    "PATCH /api/v1/mlx/settings": () => {
      qwen4.peak_memory += 0.4e9;
      return settings;
    },
  });
  const { queryClient } = renderApp("/settings");
  const row = (await screen.findByText("Qwen4-35B-A3B")).closest("li");
  if (!row) throw new Error("no row");
  const length = "Qwen4 대화 길이";
  expect(
    await within(row).findByRole("button", { name: length }),
  ).toHaveTextContent("길게 · 32,000토큰 (기본)");
  expect(within(row).getByText(/최대 약 8.8 GB/)).toBeInTheDocument();
  expect(within(row).getByText("이 Mac에는 빠듯해요")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: length })).toHaveLength(1);

  // The amount is the server's, asked again at once.
  await pickOption(length, "아주 길게 · 64,000토큰");
  expect(await within(row).findByText(/최대 약 9.2 GB/)).toBeInTheDocument();
  await pickOption("Qwen4를 담아 둘 메모리", "3.0 GB");
  expect(await within(row).findByText(/최대 약 9.6 GB/)).toBeInTheDocument();
  expect(await bodies(requests, "PATCH /api/v1/mlx/settings")).toEqual([
    { qwen4_context: 64000 },
    { qwen4_pool: "3.0" },
  ]);

  // Where it cannot be had there is nothing to set.
  listed.unavailable = "mlx_platform";
  queryClient.invalidateQueries({ queryKey: ["mlx", "models"] });
  await vi.waitFor(() =>
    expect(screen.queryByRole("button", { name: length })).toBeNull(),
  );
});

test("turbo mode is on, and its fastest step waits for the new file", async () => {
  const qwen4 = {
    ...{ key: "qwen4-35b", label: "Qwen4-35B-A3B", repo: "org/qwen4" },
    ...{ role: "chat", size: 34.3e9, fit: "ok", license: "Apache-2.0" },
    ...{ family: "Qwen4-35B-A3B", variant: "4비트", quality: "큰 모델" },
    ...{ note: "큰 모델", verified: true, recommended: true, vision: true },
    ...{ state: "ready", in_use: true, provider_id: null, job_id: null },
    extra_size: 1.6e9,
    peak_memory: 8.8e9,
  };
  const settings = { answer_tokens: 4096, qwen4_turbo: "extreme" };
  const requests = stubApi({
    ...base,
    "GET /api/v1/mlx/models": () => ({ unavailable: null, models: [qwen4] }),
    "GET /api/v1/mlx/settings": settings,
    "PATCH /api/v1/mlx/settings": settings,
  });
  const { queryClient } = renderApp("/settings");
  // Saved, but without its file: what runs is shown.
  const turbo = await screen.findByRole("button", { name: "Qwen4 터보 모드" });
  expect(turbo).toHaveTextContent("켜기");
  fireEvent.click(turbo);
  const fastest = screen.getByRole("option", { name: /최고 속도.*새 파일/ });
  expect(fastest).toHaveAttribute("aria-disabled", "true");
  fireEvent.click(fastest);
  fireEvent.keyDown(screen.getByRole("listbox"), { key: "End" });
  fireEvent.keyDown(screen.getByRole("listbox"), { key: "Enter" });
  expect(await bodies(requests, "PATCH /api/v1/mlx/settings")).toEqual([]);
  fireEvent.keyDown(screen.getByRole("listbox"), { key: "Escape" });

  qwen4.extra_size = 0;
  queryClient.invalidateQueries({ queryKey: ["mlx", "models"] });
  await vi.waitFor(() => expect(turbo).toHaveTextContent("최고 속도"));
  settings.qwen4_turbo = "off";
  await pickOption("Qwen4 터보 모드", "끄기");
  await vi.waitFor(() => expect(turbo).toHaveTextContent("끄기"));
  await pickOption("Qwen4 터보 모드", "최고 속도");
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PATCH /api/v1/mlx/settings")).toEqual([
      { qwen4_turbo: "off" },
      { qwen4_turbo: "extreme" },
    ]),
  );
  fireEvent.click(screen.getByRole("button", { name: "설정" }));
  const thoughts = screen.getByRole("checkbox", { name: /앞에서 한 생각/ });
  expect(thoughts).toBeChecked();
  expect(thoughts).toHaveAccessibleDescription(/몇 초 늦게.*지워요/);
  fireEvent.click(thoughts);
  await vi.waitFor(async () =>
    expect((await bodies(requests, "PATCH /api/v1/mlx/settings"))[2]).toEqual({
      qwen4_thoughts: false,
    }),
  );
});

test("a downloaded Qwen4 offers its new file, and gets it on a click", async () => {
  const qwen4 = {
    ...{ key: "qwen4-35b", label: "Qwen4-35B-A3B", repo: "org/qwen4" },
    ...{ role: "chat", size: 34.3e9, fit: "ok", license: "Apache-2.0" },
    ...{ family: "Qwen4-35B-A3B", variant: "4비트", quality: "큰 모델" },
    ...{ note: "큰 모델", verified: true, recommended: true, vision: true },
    ...{ state: "ready", in_use: true, provider_id: null, extra_size: 1.6e9 },
    peak_memory: 8.8e9,
    job_id: null as string | null,
  };
  const listed = () => ({ unavailable: null, models: [qwen4] });
  const requests = stubApi({
    ...base,
    "GET /api/v1/mlx/models": listed,
    "GET /api/v1/mlx/settings": {},
    "POST /api/v1/mlx/models/qwen4-35b/extra": () => {
      qwen4.job_id = "j1";
      return listed();
    },
  });
  renderApp("/settings");
  const button = await screen.findByRole("button", {
    name: "새 파일 받기 · 1.6 GB",
  });
  expect(requests.some((r) => r.method === "POST")).toBe(false);
  fireEvent.click(button);
  expect(await screen.findByText(/받는 중/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /새 파일 받기/ })).toBeNull();
  expect(screen.getByText("사용 중")).toBeInTheDocument();
});

test.each([
  ["a model", "absent", 202],
  ["a model, just as it ends", "ready", 409],
  ["the extra file of a model that stays", "extra", 202],
])(
  "cancelling the download of %s asks first and gives the row back",
  async (_, end, status) => {
    const extra = end === "extra";
    const model = {
      ...{ key: "qwen4-35b", label: "Qwen4-35B-A3B", repo: "org/qwen4" },
      ...{ role: "chat", size: 34.3e9, fit: "ok", license: "Apache-2.0" },
      ...{ family: "", variant: "", quality: "", note: "큰 모델" },
      ...{ verified: true, recommended: true, vision: true, in_use: false },
      ...{
        state: extra ? "ready" : "downloading",
        job_id: "j1" as string | null,
      },
      ...{ provider_id: null, extra_size: extra ? 1.6e9 : 0, peak_memory: 0 },
    };
    const job = {
      id: "j1",
      name: "모델 받기: Qwen4-35B-A3B",
      kind: "download",
    };
    const requests = stubApi({
      ...base,
      "GET /api/v1/jobs": [{ ...job, status: "running", log: [] }],
      "GET /api/v1/mlx/models": () => ({ unavailable: null, models: [model] }),
      "GET /api/v1/mlx/settings": {},
      "POST /api/v1/jobs/j1/cancel": () =>
        Response.json({ detail: "job is not running" }, { status }),
    });
    const { queryClient } = renderApp("/settings");
    const name = "모델 받기: Qwen4-35B-A3B 취소";
    const cancels = () => requests.filter((r) => r.url.endsWith("/cancel"));
    fireEvent.click(await screen.findByRole("button", { name }));
    const dialog = screen.getByRole("dialog", { name: "받기를 취소할까요?" });
    expect(dialog).toHaveTextContent(/처음부터/);
    expect(/이미 받은 모델은 그대로/.test(dialog.textContent ?? "")).toBe(
      extra,
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "계속 받기" }));
    expect(cancels()).toHaveLength(0);

    fireEvent.click(screen.getByRole("button", { name }));
    fireEvent.click(within(dialog).getByRole("button", { name: "받기 취소" }));
    expect(await screen.findByText(/취소하는 중/)).toBeInTheDocument();
    await vi.waitFor(() => expect(cancels()).toHaveLength(1));
    expect(screen.getByRole("button", { name })).toBeDisabled();

    model.job_id = null;
    model.state = extra ? "ready" : end;
    act(() =>
      handleMessage(queryClient, {
        type: "job.updated",
        job: { ...job, status: "cancelled" },
      }),
    );
    const next = { absent: "받기", ready: "기본 모델로 사용" }[end];
    expect(
      await screen.findByRole("button", { name: next ?? /새 파일 받기/ }),
    ).toBeEnabled();
    expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  },
);

test("a question about a download that ends meanwhile goes away with it", async () => {
  const state = { installed: false, installing: true, open: false };
  const requests = stubApi({
    ...base,
    "GET /api/v1/jobs": [
      {
        ...{ id: "b1", name: "에이전트 브라우저 내려받기", kind: "download" },
        ...{ status: "running", ref: "browser", log: ["40% of 90 MiB"] },
      },
    ],
  });
  renderApp("/settings?tab=system");
  await screen.findByRole("button", { name: "검색·명령" });
  const show = (over: object) =>
    act(() =>
      handleBrowser({ type: "state", ...state, ...over } as Parameters<
        typeof handleBrowser
      >[0]),
    );
  show({});
  fireEvent.click(
    await screen.findByRole("button", {
      name: "에이전트 브라우저 내려받기 취소",
    }),
  );
  expect(screen.getByRole("dialog", { name: /받기를 취소/ })).toBeVisible();
  show({ installed: true, installing: false });
  expect(screen.queryByRole("dialog", { name: /받기를 취소/ })).toBeNull();
  expect(
    screen.getByRole("button", { name: "브라우저 패널 열기" }),
  ).toBeInTheDocument();
  expect(requests.some((r) => r.method === "POST")).toBe(false);
});

test("stopping an answer that repeats itself is on, and off with one click", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/mlx/models": { unavailable: null, models: [] },
    "GET /api/v1/mlx/settings": { answer_tokens: 4096, stop_repeats: true },
    "PATCH /api/v1/mlx/settings": { answer_tokens: 4096, stop_repeats: false },
  });
  renderApp("/settings");
  const box = await screen.findByRole("checkbox", {
    name: "같은 말을 반복하면 멈추기",
  });
  expect(box).toBeChecked();
  fireEvent.click(box);
  await vi.waitFor(async () =>
    expect(await bodies(requests, "PATCH /api/v1/mlx/settings")).toEqual([
      { stop_repeats: false }, // nothing else is sent
    ]),
  );
});

test("전부 자동 is allowed after a question that says what it means, and taken back without one", async () => {
  let allowed = false;
  const requests = stubApi({
    ...base,
    "GET /api/v1/settings/full-auto": () => ({ allowed }),
    "PUT /api/v1/settings/full-auto": () => {
      allowed = !allowed;
      return { allowed };
    },
  });
  const key = "PUT /api/v1/settings/full-auto";
  renderApp("/settings?tab=automation");
  const box = () => screen.findByRole("checkbox", { name: /전부 자동/ });
  fireEvent.click(await box());
  const dialog = await screen.findByRole("dialog", {
    name: "‘전부 자동’을 허용할까요?",
  });
  expect(dialog).toHaveTextContent("할 일과 일정을 묻지 않고 지워요");
  expect(await bodies(requests, key)).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "허용" }));
  await vi.waitFor(async () => expect(await box()).toBeChecked());
  fireEvent.click(await box());
  await vi.waitFor(async () => expect(await box()).not.toBeChecked());
  expect(await bodies(requests, key)).toEqual([
    { allowed: true },
    { allowed: false },
  ]);
});

test("the system tab reads in English", async () => {
  const en = await english();
  en.stubApi(base);
  en.renderApp("/settings?tab=system");
  await screen.findByRole("heading", { level: 1, name: "Settings" });
  expect(
    within(screen.getByRole("tablist", { name: "Settings sections" }))
      .getAllByRole("tab")
      .map((tab) => tab.textContent),
  ).toEqual(["Models", "Knowledge", "Automation", "System"]);
  const theme = within(screen.getByRole("region", { name: "Theme" }));
  for (const name of ["System", "Light", "Dark"])
    expect(theme.getByRole("button", { name })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Version" })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Setup" })).toHaveTextContent(
    "Open again",
  );
  // Always in their own names, so neither reader is lost.
  const choice = within(
    screen.getByRole("region", { name: "언어 · Language" }),
  );
  expect(choice.getByRole("button", { name: "English" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(choice.getByRole("button", { name: "한국어" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );
});

test("another language is saved and the page opens again in it", async () => {
  const reload = vi.fn();
  vi.stubGlobal("location", { origin: location.origin, reload });
  let answer = 500;
  const requests = stubApi({
    ...base,
    "PUT /api/v1/settings/language": () =>
      Response.json({ language: "en" }, { status: answer }),
  });
  renderApp("/settings?tab=system");
  const choice = within(
    await screen.findByRole("region", { name: "언어 · Language" }),
  );
  fireEvent.click(choice.getByRole("button", { name: "한국어" })); // already
  fireEvent.click(choice.getByRole("button", { name: "English" }));
  expect(await choice.findByRole("alert")).toHaveTextContent(
    "언어를 바꾸지 못했어요",
  );
  expect(reload).not.toHaveBeenCalled();
  answer = 200;
  fireEvent.click(choice.getByRole("button", { name: "English" }));
  await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  expect(await bodies(requests, "PUT /api/v1/settings/language")).toEqual([
    { language: "en" },
    { language: "en" },
  ]);
  expect(localStorage.getItem("argos.language")).toBe("en");
  localStorage.setItem("argos.language", "ko");
});
