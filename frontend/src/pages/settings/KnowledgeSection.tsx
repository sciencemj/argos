import { useEffect, useState } from "react";
import {
  type KnowledgeSettings,
  type MlxEmbeddingModel,
  useDeleteMlxModel,
  useDownloadMlxModel,
  useIndexNow,
  useJobs,
  useKnowledgeSettings,
  useProviders,
  useSaveKnowledgeConfig,
  useSaveObsidian,
  useSpaces,
} from "../../api";
import {
  btn,
  Chip,
  card,
  ErrorText,
  field,
  label,
  localityLabel,
  SelectMenu,
} from "../../ui";

const UNAVAILABLE: Record<string, string> = {
  mlx_platform:
    "앱 안 MLX 모델은 Apple Silicon Mac에서만 돌아요. 외부 로컬 프로바이더를 쓰세요.",
  mlx_missing:
    "이 설치에는 MLX 임베딩 라이브러리가 없어요 (개발: uv sync --extra mlx). 외부 로컬 프로바이더를 쓸 수 있어요.",
};

const megabytes = (bytes: number) => `${Math.round(bytes / 1e6)} MB`;

const EMBEDDER: Record<KnowledgeSettings["status"]["embedder"], string> = {
  ready: "의미 검색 켜짐",
  off: "의미 검색 꺼짐 (글자 검색만)",
  unavailable:
    "임베딩 모델을 쓸 수 없어요 (꺼졌거나 이 Mac·내 네트워크에 없음). 글자 검색만 해요.",
};

const STATUS: Record<string, string> = {
  ready: "완료",
  pending: "대기",
  indexing: "색인 중",
  error: "오류",
};

function Status({ settings }: { settings: KnowledgeSettings }) {
  const { status } = settings;
  const counts = Object.entries(status.docs)
    .map(([key, n]) => `${STATUS[key] ?? key} ${n}`)
    .join(" · ");
  return (
    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-[12.5px]">
      <dt className="text-meta">임베딩</dt>
      <dd className="m-0 text-text-2">{EMBEDDER[status.embedder]}</dd>
      <dt className="text-meta">벡터 검색</dt>
      <dd className="m-0 text-text-2">
        {status.vector_backend === "sqlite-vec"
          ? "sqlite-vec"
          : "Python 계산 (sqlite-vec 없음)"}
      </dd>
      <dt className="text-meta">문서 해석</dt>
      <dd className="m-0 text-text-2">
        {status.docling ? "Docling" : "내장 해석기 (Docling 없음)"}
      </dd>
      <dt className="text-meta">문서</dt>
      <dd className="m-0 text-text-2">{counts || "없음"}</dd>
    </dl>
  );
}

function MlxRow({
  model,
  chosen,
  blocked,
  progress,
}: {
  model: MlxEmbeddingModel;
  chosen: boolean;
  blocked: boolean;
  progress?: string;
}) {
  const save = useSaveKnowledgeConfig();
  const download = useDownloadMlxModel();
  const remove = useDeleteMlxModel();
  const busy = save.isPending || download.isPending || remove.isPending;
  return (
    <li className="flex flex-col gap-1.5 border-b border-line-soft py-3 last:border-b-0">
      <div className="flex min-h-9 flex-wrap items-center gap-2">
        <span className="text-[13.5px] font-medium text-ink">
          {model.label}
        </span>
        <Chip>{megabytes(model.size)}</Chip>
        <Chip>{model.dim}차원</Chip>
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {model.state === "ready" && chosen && <Chip>사용 중</Chip>}
          {model.state === "ready" && !chosen && (
            <>
              <button
                type="button"
                className={btn.ghost}
                disabled={busy}
                onClick={() => remove.mutate(model.key)}
              >
                지우기
              </button>
              <button
                type="button"
                className={btn.outline}
                disabled={busy || blocked}
                onClick={() =>
                  save.mutate({ source: "mlx", mlx_model: model.key })
                }
              >
                사용
              </button>
            </>
          )}
          {model.state === "absent" && (
            <button
              type="button"
              className={btn.outline}
              disabled={busy || blocked}
              onClick={() => download.mutate(model.key)}
            >
              받기
            </button>
          )}
          {model.state === "downloading" && (
            <span className="text-[12.5px] text-text-2">
              받는 중{progress ? ` · ${progress}` : "…"}
            </span>
          )}
        </span>
      </div>
      <span className="text-[12px] text-meta">
        {model.note} · {model.license}
      </span>
      <ErrorText error={save.error ?? download.error ?? remove.error} />
    </li>
  );
}

/** Where embeddings come from: an in-app MLX catalog model (no Ollama needed) or a
 * local Ollama / OpenAI-compatible connection. Another model re-indexes everything. */
function Embedding({ settings }: { settings: KnowledgeSettings }) {
  const { config, mlx } = settings;
  const { data: providers = [] } = useProviders();
  const { data: jobs = [] } = useJobs();
  const save = useSaveKnowledgeConfig();
  const [view, setView] = useState<"mlx" | "provider">(
    config.source === "provider" ? "provider" : "mlx",
  );
  const [providerId, setProviderId] = useState(
    config.embedding_provider_id ?? undefined,
  );
  const [model, setModel] = useState(config.embedding_model ?? "");
  // Only connections that can serve /v1/embeddings and run on this Mac or my network.
  const usable = providers.filter(
    (p) =>
      (p.kind === "ollama" || p.kind === "openai") && p.locality !== "cloud",
  );
  const current =
    config.source === "mlx"
      ? `${mlx.models.find((m) => m.key === config.mlx_model)?.label ?? config.mlx_model} (앱 안 MLX)`
      : config.source === "provider"
        ? `${providers.find((p) => p.id === config.embedding_provider_id)?.name ?? "연결"} · ${config.embedding_model}`
        : "없음 (글자 검색만)";
  const views = [
    ["mlx", "내장 MLX 모델 (추천)"],
    ["provider", "외부 로컬 프로바이더 (Ollama 등)"],
  ] as const;
  return (
    <div className="flex flex-col gap-3">
      <span className={label}>임베딩 모델</span>
      <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-text-2">
        <span>지금: {current}</span>
        {config.source !== "off" && (
          <button
            type="button"
            className={btn.ghost}
            disabled={save.isPending}
            onClick={() => save.mutate({ source: "off" })}
          >
            의미 검색 끄기
          </button>
        )}
      </div>
      <p className="m-0 text-[12px] text-meta">
        모델을 바꾸면 모든 자료를 새 모델로 다시 색인해요. 다시 색인하는 동안 그
        자료는 검색에 나오지 않아요.
      </p>
      <div className="flex flex-wrap gap-2">
        {views.map(([value, name]) => (
          <button
            key={value}
            type="button"
            aria-pressed={view === value}
            className={
              view === value ? `${btn.outline} bg-inset text-ink` : btn.ghost
            }
            onClick={() => setView(value)}
          >
            {name}
          </button>
        ))}
      </div>
      {view === "mlx" ? (
        <>
          {mlx.unavailable && (
            <p className="m-0 text-[12.5px] text-danger">
              {UNAVAILABLE[mlx.unavailable]}
            </p>
          )}
          <ul
            aria-label="앱 안 임베딩 모델"
            className="m-0 flex list-none flex-col p-0"
          >
            {mlx.models.map((m) => (
              <MlxRow
                key={m.key}
                model={m}
                chosen={config.source === "mlx" && config.mlx_model === m.key}
                blocked={mlx.unavailable != null}
                progress={jobs.find((j) => j.id === m.job_id)?.log?.at(-1)}
              />
            ))}
          </ul>
        </>
      ) : (
        <form
          className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-end gap-4 max-md:grid-cols-1"
          onSubmit={(e) => {
            e.preventDefault();
            if (providerId && model.trim())
              save.mutate({
                source: "provider",
                embedding_provider_id: providerId,
                embedding_model: model.trim(),
              });
          }}
        >
          <SelectMenu
            label="임베딩 연결"
            value={providerId}
            placeholder="연결을 고르세요"
            onChange={setProviderId}
            options={usable.map((p) => ({
              value: p.id,
              label: p.name,
              hint: `${p.kind} · ${localityLabel(p.locality)}${p.enabled ? "" : " · 꺼짐"}`,
            }))}
          />
          <input
            aria-label="임베딩 모델 이름"
            className={field}
            placeholder="예: nomic-embed-text"
            value={model}
            onChange={(e) => setModel(e.target.value)}
          />
          <button
            type="submit"
            className={btn.outline}
            disabled={!providerId || !model.trim() || save.isPending}
          >
            저장
          </button>
        </form>
      )}
      <ErrorText error={save.error} />
    </div>
  );
}

/** The embedding model (local only), the Obsidian vault and the index's state. */
export function KnowledgeSection() {
  const { data: settings } = useKnowledgeSettings();
  const { data: spaces = [] } = useSpaces();
  const saveVault = useSaveObsidian();
  const index = useIndexNow();
  const [vault, setVault] = useState("");
  const [vaultSpace, setVaultSpace] = useState<string | undefined>();

  useEffect(() => {
    setVault(settings?.obsidian?.path ?? "");
    setVaultSpace(settings?.obsidian?.space_id);
  }, [settings]);

  if (!settings) return null;
  const spaceOptions = spaces
    .filter((s) => s.kind !== "system")
    .map((s) => ({ value: s.id, label: s.name }));

  return (
    <section
      className={`${card} flex flex-col gap-4 p-5`}
      aria-labelledby="knowledge"
    >
      <h2 id="knowledge" className="m-0 text-[15px] font-medium text-ink">
        자료와 지식
      </h2>
      <p className="m-0 text-[12.5px] text-meta">
        올린 파일·연결한 폴더·옵시디언 노트를 이 Mac 안에서 읽고 색인해요. 의미
        검색용 임베딩 모델은 비공개 자료도 다루므로 이 Mac이나 내 네트워크의
        모델만 쓸 수 있어요.
      </p>
      <Status settings={settings} />

      <Embedding settings={settings} />

      <form
        className="flex flex-col gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          saveVault.mutate({
            path: vault.trim() || null,
            space_id: vaultSpace,
          });
        }}
      >
        <span className={label}>옵시디언 볼트 (읽기 전용)</span>
        <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,1fr)] gap-4 max-md:grid-cols-1">
          <input
            aria-label="옵시디언 볼트 경로"
            className={`${field} font-mono text-[13px]`}
            placeholder="/Users/나/Documents/Obsidian Vault"
            value={vault}
            onChange={(e) => setVault(e.target.value)}
          />
          <SelectMenu
            label="볼트를 넣을 스페이스"
            value={vaultSpace}
            placeholder="내 공간"
            onChange={setVaultSpace}
            options={spaceOptions}
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            className={btn.outline}
            disabled={saveVault.isPending}
          >
            저장
          </button>
          {settings.obsidian && (
            <button
              type="button"
              className={btn.ghost}
              disabled={saveVault.isPending}
              onClick={() => saveVault.mutate({ path: null })}
            >
              연결 해제
            </button>
          )}
          <button
            type="button"
            className={`${btn.ghost} ml-auto`}
            disabled={index.isPending}
            onClick={() => index.mutate({ force: true })}
          >
            {index.isPending ? "다시 색인하는 중…" : "전체 다시 색인"}
          </button>
        </div>
        <ErrorText error={saveVault.error ?? index.error} />
      </form>
    </section>
  );
}
