import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Citation, KnowledgeDoc, KnowledgeSettings } from "./api";
import { cloudProvider, localProvider, spaces } from "./fixtures";
import { pickOption } from "./test-select";
import { renderApp, stubApi } from "./test-utils";

afterEach(() => vi.unstubAllGlobals());

const at = "2026-12-06T08:00:00+00:00";
const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/approvals": [],
  "GET /api/v1/health": { status: "ok", version: "x" },
  "GET /api/v1/bots": [],
  "GET /api/v1/providers": [cloudProvider, localProvider],
};

const doc = (over: Partial<KnowledgeDoc>): KnowledgeDoc => ({
  id: "d1",
  space_id: "s-algo",
  source_type: "upload",
  source_id: null,
  rel_path: "강의.pdf",
  title: "강의.pdf",
  size: 10,
  status: "ready",
  error: null,
  parser: "pypdf",
  chunk_count: 12,
  page_count: 30,
  embed_model: "nomic-embed-text",
  indexed_at: at,
  updated_at: at,
  ...over,
});

const hit: Citation = {
  doc_id: "d1",
  chunk_id: "c1",
  space_id: "s-algo",
  title: "강의.pdf",
  rel_path: "강의.pdf",
  source_type: "upload",
  page: 3,
  section: "스케줄링",
  snippet: "라운드 로빈은 시간 할당량마다 바꾼다",
  score: 0.03,
  matched: ["lexical", "semantic"],
};

test("the 자료 tab uploads files, shows indexing state and cites search hits", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/spaces/s-algo/knowledge": {
      docs: [
        doc({}),
        doc({
          id: "d2",
          rel_path: "notes/깨진.docx",
          source_type: "linked_folder",
          status: "error",
          error: "DOCX: bad zip",
          chunk_count: 0,
          page_count: null,
          parser: null,
        }),
      ],
      sources: [
        {
          id: "k1",
          space_id: "s-algo",
          kind: "folder",
          path: "/Users/me/notes",
          created_at: at,
        },
      ],
    },
    "POST /api/v1/spaces/s-algo/files": () =>
      Response.json(doc({ id: "d3", rel_path: "새.md", status: "pending" }), {
        status: 201,
      }),
    "GET /api/v1/knowledge/search": [hit],
    "POST /api/v1/spaces/s-algo/folders": () =>
      Response.json(
        {
          detail: "outside",
          code: "folder_root",
        },
        { status: 403 },
      ),
  });
  renderApp("/s/s-algo?tab=knowledge");

  const files = await screen.findByRole("region", { name: "파일" });
  expect(await within(files).findByText("강의.pdf")).toBeInTheDocument();
  expect(
    within(files).getByText("조각 12개 · 30쪽 · pypdf"),
  ).toBeInTheDocument();
  expect(within(files).getByText("오류")).toBeInTheDocument();
  expect(within(files).getByText("DOCX: bad zip")).toBeInTheDocument();
  // Linked files cannot be deleted here; uploads can.
  expect(
    within(files).queryByRole("button", { name: "깨진.docx 지우기" }),
  ).toBeNull();

  const file = new File(["# 제목\n본문"], "새.md", { type: "text/markdown" });
  fireEvent.change(screen.getByLabelText("올릴 파일"), {
    target: { files: [file] },
  });
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.includes("/files?name="))).toBe(true),
  );
  const sent = requests.find((r) => r.url.includes("/files?name="));
  expect(new URL(sent?.url ?? "").searchParams.get("name")).toBe("새.md");
  expect(await sent?.clone().text()).toBe("# 제목\n본문");

  const search = screen.getByRole("region", { name: "자료 검색" });
  fireEvent.change(within(search).getByLabelText("자료에서 찾을 내용"), {
    target: { value: "라운드 로빈" },
  });
  fireEvent.click(within(search).getByRole("button", { name: "찾기" }));
  expect(
    await within(search).findByText("· 3쪽 · 스케줄링"),
  ).toBeInTheDocument();
  expect(within(search).getByText("글자")).toBeInTheDocument();
  expect(within(search).getByText("의미")).toBeInTheDocument();
  const asked = requests.find((r) => r.url.includes("/knowledge/search"));
  const params = new URL(asked?.url ?? "").searchParams;
  expect([params.get("q"), params.get("space_id")]).toEqual([
    "라운드 로빈",
    "s-algo",
  ]);

  const folders = screen.getByRole("region", { name: "연결한 폴더" });
  expect(within(folders).getByText("/Users/me/notes")).toBeInTheDocument();
  fireEvent.change(within(folders).getByLabelText("연결할 폴더 경로"), {
    target: { value: "/Volumes/usb" },
  });
  fireEvent.click(within(folders).getByRole("button", { name: "연결" }));
  expect(
    await within(folders).findByText(/허용된 위치\(기본: 홈 폴더\) 밖/),
  ).toBeInTheDocument();
});

const mlxModels = (
  over: Partial<KnowledgeSettings["mlx"]["models"][number]>[] = [],
): KnowledgeSettings["mlx"]["models"] =>
  [
    {
      key: "qwen3-embedding-0.6b",
      label: "Qwen3-Embedding-0.6B",
      repo: "mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ",
      size: 351_230_811,
      dim: 1024,
      license: "Apache-2.0",
      note: "추천",
      state: "absent" as const,
      job_id: null,
    },
    {
      key: "multilingual-e5-small",
      label: "multilingual-e5-small",
      repo: "mlx-community/multilingual-e5-small-mlx",
      size: 252_418_075,
      dim: 384,
      license: "MIT",
      note: "가벼움",
      state: "ready" as const,
      job_id: null,
    },
  ].map((m, i) => ({ ...m, ...over[i] }));

const knowledgeSettings = (
  over: Partial<KnowledgeSettings> = {},
): KnowledgeSettings => ({
  config: { source: "off" },
  obsidian: null,
  status: {
    docling: false,
    vector_backend: "sqlite-vec",
    embedder: "off",
    docs: { ready: 3, error: 1 },
  },
  mlx: { unavailable: null, models: mlxModels() },
  ...over,
});

const settingsApi = {
  ...base,
  "GET /api/v1/router": { adapter: "tev", tiers: {} },
  "GET /api/v1/budgets": [],
};

test("Settings downloads and selects an in-app MLX embedding model", async () => {
  const downloading = knowledgeSettings({
    mlx: {
      unavailable: null,
      models: mlxModels([{ state: "downloading", job_id: "j1" }]),
    },
  });
  let current = knowledgeSettings();
  const requests = stubApi({
    ...settingsApi,
    "GET /api/v1/jobs": [
      {
        id: "j1",
        name: "모델 받기: Qwen3-Embedding-0.6B",
        kind: "download",
        status: "running",
        started_at: at,
        finished_at: null,
        error: null,
        ref: "qwen3-embedding-0.6b",
        log: ["받는 중 40%"],
      },
    ],
    "GET /api/v1/knowledge/settings": () => current,
    "POST /api/v1/knowledge/mlx-models/qwen3-embedding-0.6b/download": () => {
      current = downloading;
      return current;
    },
    "PUT /api/v1/knowledge/settings": () => {
      current = knowledgeSettings({
        config: { source: "mlx", mlx_model: "multilingual-e5-small" },
        status: { ...knowledgeSettings().status, embedder: "ready" },
      });
      return current;
    },
  });
  renderApp("/settings?tab=knowledge");
  const section = await screen.findByRole("region", { name: "자료와 지식" });
  expect(
    within(section).getByText("의미 검색 꺼짐 (글자 검색만)"),
  ).toBeTruthy();
  expect(within(section).getByText("완료 3 · 오류 1")).toBeTruthy();
  expect(within(section).getByText("내장 해석기 (Docling 없음)")).toBeTruthy();
  expect(
    within(section).getByRole("button", { name: "내장 MLX 모델 (추천)" }),
  ).toHaveAttribute("aria-pressed", "true");
  const list = within(section).getByRole("list", { name: "앱 안 임베딩 모델" });
  expect(within(list).getByText("351 MB")).toBeTruthy();
  expect(within(list).getByText("1024차원")).toBeTruthy();

  const [qwen, e5] = within(list).getAllByRole("listitem");
  fireEvent.click(within(qwen).getByRole("button", { name: "받기" }));
  expect(await within(qwen).findByText("받는 중 · 받는 중 40%")).toBeTruthy();
  expect(
    requests.some((r) =>
      r.url.endsWith("/knowledge/mlx-models/qwen3-embedding-0.6b/download"),
    ),
  ).toBe(true);

  fireEvent.click(within(e5).getByRole("button", { name: "사용" }));
  await vi.waitFor(() =>
    expect(requests.some((r) => r.method === "PUT")).toBe(true),
  );
  const put = requests.find((r) => r.method === "PUT");
  expect(await put?.clone().json()).toEqual({
    source: "mlx",
    mlx_model: "multilingual-e5-small",
  });
  expect(
    await within(section).findByText("지금: multilingual-e5-small (앱 안 MLX)"),
  ).toBeTruthy();
});

test("Without MLX the catalog says why; a local provider can be used instead", async () => {
  const requests = stubApi({
    ...settingsApi,
    "GET /api/v1/knowledge/settings": knowledgeSettings({
      mlx: { unavailable: "mlx_platform", models: mlxModels() },
    }),
    "PUT /api/v1/knowledge/settings": knowledgeSettings(),
    "PUT /api/v1/knowledge/obsidian": knowledgeSettings(),
  });
  renderApp("/settings?tab=knowledge");
  const section = await screen.findByRole("region", { name: "자료와 지식" });
  expect(
    within(section).getByText(/Apple Silicon Mac에서만 돌아요/),
  ).toBeTruthy();
  for (const button of within(section).getAllByRole("button", {
    name: /^(받기|사용)$/,
  }))
    expect(button).toBeDisabled();

  fireEvent.click(
    within(section).getByRole("button", {
      name: "외부 로컬 프로바이더 (Ollama 등)",
    }),
  );
  // Cloud connections are not offered for embeddings.
  fireEvent.click(within(section).getByRole("button", { name: "임베딩 연결" }));
  expect(await screen.findByRole("option", { name: /Ollama/ })).toBeTruthy();
  expect(screen.queryByRole("option", { name: /Claude/ })).toBeNull();
  fireEvent.click(screen.getByRole("option", { name: /Ollama/ }));
  fireEvent.change(within(section).getByLabelText("임베딩 모델 이름"), {
    target: { value: "nomic-embed-text" },
  });
  fireEvent.click(within(section).getAllByRole("button", { name: "저장" })[0]);
  await vi.waitFor(() =>
    expect(
      requests.some(
        (r) => r.url.endsWith("/knowledge/settings") && r.method === "PUT",
      ),
    ).toBe(true),
  );
  const saved = requests.find(
    (r) => r.url.endsWith("/knowledge/settings") && r.method === "PUT",
  );
  expect(await saved?.clone().json()).toEqual({
    source: "provider",
    embedding_provider_id: "p-local",
    embedding_model: "nomic-embed-text",
  });

  fireEvent.change(within(section).getByLabelText("옵시디언 볼트 경로"), {
    target: { value: "/Users/me/Vault" },
  });
  await pickOption("볼트를 넣을 스페이스", "알고리즘");
  fireEvent.click(within(section).getAllByRole("button", { name: "저장" })[1]);
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.endsWith("/knowledge/obsidian"))).toBe(
      true,
    ),
  );
  const vault = requests.find((r) => r.url.endsWith("/knowledge/obsidian"));
  expect(await vault?.clone().json()).toEqual({
    path: "/Users/me/Vault",
    space_id: "s-algo",
  });
});
