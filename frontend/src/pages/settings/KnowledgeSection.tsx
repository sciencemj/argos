import { useEffect, useState } from "react";
import {
  type Job,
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
import { t } from "../../i18n";
import {
  btn,
  Chip,
  card,
  ErrorText,
  field,
  label,
  localityLabel,
  SectionTitle,
  SelectMenu,
} from "../../ui";
import { JobProgress } from "./JobProgress";

const UNAVAILABLE: Record<string, string> = {
  mlx_platform: t(
    "앱 안 MLX 모델은 Apple Silicon Mac에서만 돌아요. 외부 로컬 프로바이더를 쓰세요.",
    "In-app MLX models only run on Macs with Apple silicon. Use an external local provider instead.",
  ),
  mlx_missing: t(
    "이 설치에는 MLX 임베딩 라이브러리가 없어요 (개발: uv sync). 외부 로컬 프로바이더를 쓸 수 있어요.",
    "This install doesn't have the MLX embedding library (development: uv sync). You can use an external local provider.",
  ),
};

const megabytes = (bytes: number) => `${Math.round(bytes / 1e6)} MB`;

const EMBEDDER: Record<KnowledgeSettings["status"]["embedder"], string> = {
  ready: t("의미 검색 켜짐", "Semantic search is on"),
  off: t(
    "의미 검색 꺼짐 (글자 검색만)",
    "Semantic search is off (text search only)",
  ),
  unavailable: t(
    "임베딩 모델을 쓸 수 없어요 (꺼졌거나 이 Mac·내 네트워크에 없음). 글자 검색만 해요.",
    "The embedding model isn't available (turned off, or not on this Mac or your network). Only text search works.",
  ),
};

const STATUS: Record<string, string> = {
  ready: t("완료", "ready"),
  pending: t("대기", "waiting"),
  indexing: t("색인 중", "indexing"),
  error: t("오류", "failed"),
};

function Status({ settings }: { settings: KnowledgeSettings }) {
  const { status } = settings;
  const counts = Object.entries(status.docs)
    .map(([key, n]) =>
      t(`${STATUS[key] ?? key} ${n}`, `${n} ${STATUS[key] ?? key}`),
    )
    .join(" · ");
  return (
    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-[12px]">
      <dt className="text-meta">{t("임베딩", "Embeddings")}</dt>
      <dd className="m-0 text-text-2">{EMBEDDER[status.embedder]}</dd>
      <dt className="text-meta">{t("벡터 검색", "Vector search")}</dt>
      <dd className="m-0 text-text-2">
        {status.vector_backend === "sqlite-vec"
          ? "sqlite-vec"
          : t(
              "Python 계산 (sqlite-vec 없음)",
              "Computed in Python (no sqlite-vec)",
            )}
      </dd>
      <dt className="text-meta">{t("문서 해석", "Document parsing")}</dt>
      <dd className="m-0 text-text-2">
        {status.docling
          ? "Docling"
          : t("내장 해석기 (Docling 없음)", "Built-in parser (no Docling)")}
      </dd>
      <dt className="text-meta">{t("문서", "Documents")}</dt>
      <dd className="m-0 text-text-2">{counts || t("없음", "None")}</dd>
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
  progress?: Job;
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
        <Chip>{t(`${model.dim}차원`, `${model.dim} dimensions`)}</Chip>
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {model.state === "ready" && chosen && (
            <Chip>{t("사용 중", "In use")}</Chip>
          )}
          {model.state === "ready" && !chosen && (
            <>
              <button
                type="button"
                className={btn.ghost}
                disabled={busy}
                onClick={() => remove.mutate(model.key)}
              >
                {t("지우기", "Delete")}
              </button>
              <button
                type="button"
                className={btn.outline}
                disabled={busy || blocked}
                onClick={() =>
                  save.mutate({ source: "mlx", mlx_model: model.key })
                }
              >
                {t("사용", "Use")}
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
              {t("받기", "Download")}
            </button>
          )}
          {model.state === "downloading" && (
            <JobProgress job={progress} label={t("받는 중", "Downloading")} />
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
      ? t(
          `${mlx.models.find((m) => m.key === config.mlx_model)?.label ?? config.mlx_model} (앱 안 MLX)`,
          `${mlx.models.find((m) => m.key === config.mlx_model)?.label ?? config.mlx_model} (in-app MLX)`,
        )
      : config.source === "provider"
        ? `${providers.find((p) => p.id === config.embedding_provider_id)?.name ?? t("연결", "Connection")} · ${config.embedding_model}`
        : t("없음 (글자 검색만)", "None (text search only)");
  const views = [
    ["mlx", t("내장 MLX 모델 (추천)", "Built-in MLX models (recommended)")],
    [
      "provider",
      t(
        "외부 로컬 프로바이더 (Ollama 등)",
        "External local provider (e.g. Ollama)",
      ),
    ],
  ] as const;
  return (
    <div className="flex flex-col gap-3">
      <span className={label}>{t("임베딩 모델", "Embedding model")}</span>
      <div className="flex flex-wrap items-center gap-2 text-[12px] text-text-2">
        <span>
          {t("지금", "Current")}: {current}
        </span>
        {config.source !== "off" && (
          <button
            type="button"
            className={btn.ghost}
            disabled={save.isPending}
            onClick={() => save.mutate({ source: "off" })}
          >
            {t("의미 검색 끄기", "Turn off semantic search")}
          </button>
        )}
      </div>
      <p className="m-0 text-[12px] text-meta">
        {t(
          "모델을 바꾸면 모든 자료를 새 모델로 다시 색인해요. 다시 색인하는 동안 그 자료는 검색에 나오지 않아요.",
          "Changing the model re-indexes all your files with the new one. A file doesn't show up in search while it's being re-indexed.",
        )}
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
            <p className="m-0 text-[12px] text-danger">
              {UNAVAILABLE[mlx.unavailable]}
            </p>
          )}
          <ul
            aria-label={t("앱 안 임베딩 모델", "In-app embedding models")}
            className="m-0 flex list-none flex-col p-0"
          >
            {mlx.models.map((m) => (
              <MlxRow
                key={m.key}
                model={m}
                chosen={config.source === "mlx" && config.mlx_model === m.key}
                blocked={mlx.unavailable != null}
                progress={jobs.find((j) => j.id === m.job_id)}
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
            label={t("임베딩 연결", "Embedding connection")}
            value={providerId}
            placeholder={t("연결을 고르세요", "Choose a connection")}
            onChange={setProviderId}
            options={usable.map((p) => ({
              value: p.id,
              label: p.name,
              hint: `${p.kind} · ${localityLabel(p.locality)}${p.enabled ? "" : t(" · 꺼짐", " · Off")}`,
            }))}
          />
          <input
            aria-label={t("임베딩 모델 이름", "Embedding model name")}
            className={field}
            placeholder={t("예: nomic-embed-text", "e.g. nomic-embed-text")}
            value={model}
            onChange={(e) => setModel(e.target.value)}
          />
          <button
            type="submit"
            className={btn.outline}
            disabled={!providerId || !model.trim() || save.isPending}
          >
            {t("저장", "Save")}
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
      <SectionTitle
        id="knowledge"
        title={t("자료와 지식", "Files and knowledge")}
        hint={t(
          "올린 파일·연결한 폴더·옵시디언 노트를 이 Mac 안에서 읽고 색인해요. 의미 검색용 임베딩 모델은 비공개 자료도 다루므로 이 Mac이나 내 네트워크의 모델만 쓸 수 있어요.",
          "Uploaded files, connected folders and Obsidian notes are read and indexed on this Mac. The embedding model for semantic search also handles private files, so it has to run on this Mac or your network.",
        )}
      />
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
        <span className={label}>
          {t("옵시디언 볼트 (읽기 전용)", "Obsidian vault (read only)")}
        </span>
        <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,1fr)] gap-4 max-md:grid-cols-1">
          <input
            aria-label={t("옵시디언 볼트 경로", "Obsidian vault path")}
            className={`${field} font-mono text-[13.5px]`}
            placeholder={t(
              "/Users/나/Documents/Obsidian Vault",
              "/Users/me/Documents/Obsidian Vault",
            )}
            value={vault}
            onChange={(e) => setVault(e.target.value)}
          />
          <SelectMenu
            label={t("볼트를 넣을 스페이스", "Space for the vault")}
            value={vaultSpace}
            placeholder={t("내 공간", "Personal space")}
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
            {t("저장", "Save")}
          </button>
          {settings.obsidian && (
            <button
              type="button"
              className={btn.ghost}
              disabled={saveVault.isPending}
              onClick={() => saveVault.mutate({ path: null })}
            >
              {t("연결 해제", "Disconnect")}
            </button>
          )}
          <button
            type="button"
            className={`${btn.ghost} ml-auto`}
            disabled={index.isPending}
            onClick={() => index.mutate({ force: true })}
          >
            {index.isPending
              ? t("다시 색인하는 중…", "Re-indexing…")
              : t("전체 다시 색인", "Re-index all")}
          </button>
        </div>
        <ErrorText error={saveVault.error ?? index.error} />
      </form>
    </section>
  );
}
