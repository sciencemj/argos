import { type FormEvent, useState } from "react";
import {
  type Provider,
  type ProviderInput,
  useCreateProvider,
  useDeleteProvider,
  useProviders,
  useUpdateProvider,
} from "../../api";
import { PlusIcon } from "../../icons";
import {
  btn,
  ConfirmDialog,
  card,
  Dialog,
  Empty,
  ErrorText,
  field,
  LocalityBadge,
  label,
  type Option,
  SelectMenu,
  Skeleton,
} from "../../ui";

type Kind = ProviderInput["kind"];

export const KIND_OPTIONS: Option<Kind>[] = [
  {
    value: "mlx_local",
    label: "앱 안 MLX",
    hint: "이 Mac에서 바로 실행 (Tev1·Qwen 등)",
  },
  { value: "ollama", label: "Ollama", hint: "Ollama 서버 (기본 이 Mac)" },
  {
    value: "openai",
    label: "OpenAI 호환",
    hint: "OpenAI·vLLM·LM Studio 등 주소",
  },
  { value: "anthropic", label: "Anthropic", hint: "Claude API 키" },
  {
    value: "claude_code",
    label: "Claude Code",
    hint: "설치된 claude CLI 로그인 사용",
  },
  { value: "codex", label: "Codex", hint: "설치된 codex CLI 로그인 사용" },
];

const kindLabel = (kind: string) =>
  KIND_OPTIONS.find((o) => o.value === kind)?.label ?? kind;

const URL_KINDS: Kind[] = ["ollama", "openai", "anthropic"];
const KEY_KINDS: Kind[] = ["openai", "anthropic"];
const PLACEHOLDER: Record<Kind, string> = {
  mlx_local: "Tev1-0.8B",
  ollama: "qwen3:8b",
  openai: "gpt-5",
  anthropic: "claude-opus-5-5",
  claude_code: "sonnet",
  codex: "gpt-5-codex",
};

type Prices = { input?: number; output?: number };

function priceOf(provider?: Provider): Prices {
  const prices = provider?.config_json?.prices as
    | Record<string, Prices>
    | undefined;
  return prices?.["*"] ?? {};
}

function ProviderDialog({
  provider,
  open,
  onClose,
}: {
  provider?: Provider;
  open: boolean;
  onClose: () => void;
}) {
  const create = useCreateProvider();
  const update = useUpdateProvider();
  const [kind, setKind] = useState<Kind>(provider?.kind ?? "ollama");
  const [name, setName] = useState(provider?.name ?? "");
  const [model, setModel] = useState(provider?.model_id ?? "");
  const [url, setUrl] = useState(provider?.base_url ?? "");
  const [key, setKey] = useState("");
  const [prices, setPrices] = useState<Prices>(priceOf(provider));
  const mutation = provider ? update : create;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const config = {
      ...(provider?.config_json ?? {}),
      prices: prices.input || prices.output ? { "*": prices } : undefined,
    };
    const common = {
      name: name.trim() || `${kindLabel(kind)} ${model.trim()}`,
      model_id: model.trim(),
      base_url: URL_KINDS.includes(kind) && url.trim() ? url.trim() : null,
      config_json: config,
      ...(key ? { api_key: key } : {}),
    };
    const done = { onSuccess: onClose };
    if (provider) update.mutate({ id: provider.id, ...common }, done);
    else create.mutate({ kind, ...common }, done);
  };

  const priceField = (which: keyof Prices, text: string) => (
    <label className="flex flex-1 flex-col gap-1">
      <span className={label}>{text}</span>
      <input
        className={field}
        type="number"
        min={0}
        step="any"
        inputMode="decimal"
        value={prices[which] ?? ""}
        onChange={(e) =>
          setPrices({
            ...prices,
            [which]: e.target.value === "" ? undefined : Number(e.target.value),
          })
        }
      />
    </label>
  );

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={provider ? "모델 연결 고치기" : "모델 연결 추가"}
    >
      <form onSubmit={submit} className="flex flex-col gap-4">
        <div className="flex flex-col gap-1">
          <span className={label}>종류</span>
          <SelectMenu
            label="종류"
            value={kind}
            options={KIND_OPTIONS}
            onChange={setKind}
            disabled={Boolean(provider)}
          />
        </div>
        <label className="flex flex-col gap-1">
          <span className={label}>모델</span>
          <input
            className={field}
            required
            value={model}
            placeholder={PLACEHOLDER[kind]}
            onChange={(e) => setModel(e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className={label}>이름 (선택)</span>
          <input
            className={field}
            value={name}
            placeholder={`${kindLabel(kind)} ${model || PLACEHOLDER[kind]}`}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        {URL_KINDS.includes(kind) && (
          <label className="flex flex-col gap-1">
            <span className={label}>주소 (비우면 기본값)</span>
            <input
              className={field}
              value={url}
              inputMode="url"
              placeholder={
                kind === "ollama" ? "http://127.0.0.1:11434/v1" : "https://…"
              }
              onChange={(e) => setUrl(e.target.value)}
            />
          </label>
        )}
        {KEY_KINDS.includes(kind) && (
          <label className="flex flex-col gap-1">
            <span className={label}>
              API 키{provider?.has_key ? " (저장됨, 바꿀 때만 입력)" : ""}
            </span>
            <input
              className={field}
              type="password"
              autoComplete="off"
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
            <span className="text-[12px] text-meta">
              키는 macOS 키체인에만 저장돼요.
            </span>
          </label>
        )}
        {kind !== "mlx_local" && kind !== "ollama" && (
          <div className="flex gap-4">
            {priceField("input", "입력 가격 ($/100만 토큰)")}
            {priceField("output", "출력 가격 ($/100만 토큰)")}
          </div>
        )}
        <ErrorText error={mutation.error} />
        <div className="mt-2 flex justify-end gap-2">
          <button type="button" className={btn.ghost} onClick={onClose}>
            취소
          </button>
          <button
            type="submit"
            className={btn.cta}
            disabled={mutation.isPending}
          >
            {provider ? "저장" : "추가하기"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function ProviderRow({ provider }: { provider: Provider }) {
  const update = useUpdateProvider();
  const remove = useDeleteProvider();
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  return (
    <li className="flex flex-col gap-1 border-t border-line-soft py-3 first:border-t-0">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`min-w-0 flex-1 truncate text-[15px] ${provider.enabled ? "text-ink" : "text-meta"}`}
        >
          {provider.name}
        </span>
        <LocalityBadge locality={provider.locality} />
        <button
          type="button"
          className={btn.ghost}
          aria-pressed={provider.enabled}
          onClick={() =>
            update.mutate({ id: provider.id, enabled: !provider.enabled })
          }
        >
          {provider.enabled ? "끄기" : "켜기"}
        </button>
        <button
          type="button"
          className={btn.ghost}
          onClick={() => setEditing(true)}
        >
          고치기
        </button>
        <button
          type="button"
          className={btn.ghost}
          onClick={() => setConfirming(true)}
        >
          삭제
        </button>
      </div>
      <span className="font-mono text-[12px] text-meta">
        {kindLabel(provider.kind)} · {provider.model_id}
        {provider.enabled ? "" : " · 꺼짐"}
      </span>
      <ErrorText error={update.error ?? remove.error} />
      {editing && (
        <ProviderDialog
          provider={provider}
          open={editing}
          onClose={() => setEditing(false)}
        />
      )}
      <ConfirmDialog
        open={confirming}
        title="모델 연결 삭제"
        message={`"${provider.name}" 연결과 저장된 API 키를 지울까요?`}
        confirm="삭제"
        danger
        onConfirm={() => remove.mutate(provider.id)}
        onClose={() => setConfirming(false)}
      />
    </li>
  );
}

export function ProvidersSection() {
  const { data: providers = [], isPending } = useProviders();
  const [adding, setAdding] = useState(false);
  return (
    <section
      aria-labelledby="providers"
      className={`${card} flex flex-col gap-3 p-5`}
    >
      <div className="flex items-center justify-between gap-2">
        <h2 id="providers" className="m-0 text-[15px] font-medium text-ink">
          모델 연결
        </h2>
        <button
          type="button"
          className={btn.cta}
          onClick={() => setAdding(true)}
        >
          <PlusIcon size={14} />
          추가하기
        </button>
      </div>
      {isPending ? (
        <Skeleton compact />
      ) : providers.length === 0 ? (
        <Empty>아직 연결한 모델이 없어요.</Empty>
      ) : (
        <ul className="content-in m-0 flex list-none flex-col p-0">
          {providers.map((p) => (
            <ProviderRow key={p.id} provider={p} />
          ))}
        </ul>
      )}
      {adding && (
        <ProviderDialog open={adding} onClose={() => setAdding(false)} />
      )}
    </section>
  );
}
