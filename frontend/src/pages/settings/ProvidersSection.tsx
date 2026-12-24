import { type FormEvent, useEffect, useState } from "react";
import {
  type Provider,
  type ProviderInput,
  useAntLogin,
  useAntStatus,
  useCreateProvider,
  useDeleteProvider,
  useProbeModels,
  useProviders,
  useUpdateProvider,
} from "../../api";
import { PlusIcon } from "../../icons";
import { ModelField } from "../../modelPicker";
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
    value: "strata",
    label: "Strata",
    hint: "메모리보다 큰 모델 (Inkling·Muse 등)",
  },
  {
    value: "openai",
    label: "OpenAI 호환",
    hint: "OpenAI·vLLM·LM Studio 등 주소",
  },
  {
    value: "anthropic",
    label: "Anthropic",
    hint: "Claude API 키 또는 ant 로그인",
  },
  {
    value: "claude_code",
    label: "Claude Code",
    hint: "설치된 claude CLI 로그인 사용",
  },
  { value: "codex", label: "Codex", hint: "설치된 codex CLI 로그인 사용" },
];

const kindLabel = (kind: string) =>
  KIND_OPTIONS.find((o) => o.value === kind)?.label ?? kind;

const URL_KINDS: Kind[] = ["ollama", "openai", "anthropic", "strata"];
const KEY_KINDS: Kind[] = ["openai", "anthropic", "strata"];
const URL_PLACEHOLDER: Partial<Record<Kind, string>> = {
  ollama: "http://127.0.0.1:11434/v1",
  strata: "http://127.0.0.1:8080/v1",
};
/** Their list needs no key or sign-in, so it is asked for right away. */
const OPEN_KINDS: Kind[] = [
  "mlx_local",
  "ollama",
  "strata",
  "claude_code",
  "codex",
];

type Effort = "" | "none" | "low" | "medium" | "high";
const EFFORT_OPTIONS: Option<Effort>[] = [
  { value: "", label: "모델 기본값", hint: "모델에 따라 아주 오래 걸려요" },
  { value: "none", label: "생각 안 함" },
  { value: "low", label: "낮게" },
  { value: "medium", label: "보통" },
  { value: "high", label: "높게" },
];

type Auth = "key" | "ant";
const AUTH_OPTIONS: Option<Auth>[] = [
  { value: "key", label: "API 키" },
  { value: "ant", label: "ant 로그인", hint: "Claude Console 계정" },
];

function AntSignIn() {
  const { data: status } = useAntStatus(true);
  const login = useAntLogin();
  if (!status) return null;
  return (
    <div className="flex flex-col items-start gap-1.5">
      {!status.installed ? (
        <p className="m-0 break-keep text-[13.5px] text-text-2">
          Anthropic의 <code>ant</code> CLI를 먼저 설치해 주세요.
        </p>
      ) : (
        <>
          <p className="m-0 text-[13.5px] text-text-2" aria-live="polite">
            {status.running
              ? "브라우저에서 로그인을 마쳐 주세요…"
              : status.signed_in
                ? "로그인돼 있어요."
                : status.failed
                  ? "로그인을 마치지 못했어요."
                  : "아직 로그인하지 않았어요."}
          </p>
          <button
            type="button"
            className={btn.ghost}
            disabled={status.running || login.isPending}
            onClick={() => login.mutate(undefined)}
          >
            {status.signed_in ? "다시 로그인" : "ant로 로그인"}
          </button>
        </>
      )}
      <span className="break-keep text-[12px] text-meta">
        토큰은 ant가 관리하고 Argos는 저장하지 않아요. 비용은 Console 조직에
        청구돼요. Claude Code도 함께 쓰면 이 로그인으로 바뀔 수 있으니, 그럴 땐
        Claude Code에서 /login을 다시 해 주세요.
      </span>
      <ErrorText error={login.error} />
    </div>
  );
}

type Price = { input?: number; output?: number };
const EVERY = "*"; // the price of models without their own

function pricesOf(provider?: Provider): Record<string, Price> {
  return (
    (provider?.config_json?.prices as Record<string, Price> | undefined) ?? {}
  );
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
  const [auth, setAuth] = useState<Auth>(
    provider?.config_json?.auth === "ant" ? "ant" : "key",
  );
  const withAnt = kind === "anthropic" && auth === "ant";
  const [effort, setEffort] = useState<Effort>(
    (provider?.config_json?.reasoning_effort as Effort | undefined) ??
      (provider ? "" : "low"),
  );
  const [prices, setPrices] = useState(pricesOf(provider));
  const [priced, setPriced] = useState(EVERY);
  const mutation = provider ? update : create;

  const probe = useProbeModels();
  const load = (of: Kind) =>
    probe.mutate(
      {
        kind: of,
        base_url: URL_KINDS.includes(of) && url.trim() ? url.trim() : null,
        config_json: of === "anthropic" && auth === "ant" ? { auth } : {},
        api_key: KEY_KINDS.includes(of) && key ? key : null,
        provider_id: provider?.id ?? null,
      },
      {
        // The only one there is needs no picking.
        onSuccess: ({ models }) =>
          models.length === 1 && setModel((now) => now || models[0].id),
      },
    );
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, as the dialog opens
  useEffect(() => {
    if (provider || OPEN_KINDS.includes(kind)) load(kind);
  }, []);
  const changeKind = (next: Kind) => {
    setKind(next);
    setModel("");
    probe.reset();
    if (OPEN_KINDS.includes(next)) load(next);
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const kept = Object.entries(prices).filter(([, p]) => p.input || p.output);
    const config = {
      ...(provider?.config_json ?? {}),
      auth: withAnt ? "ant" : undefined,
      reasoning_effort: (kind === "strata" && effort) || undefined,
      prices: kept.length ? Object.fromEntries(kept) : undefined,
    };
    const common = {
      name: name.trim() || kindLabel(kind),
      model_id: model,
      base_url:
        URL_KINDS.includes(kind) && !withAnt && url.trim() ? url.trim() : null,
      config_json: config,
      ...(key && !withAnt ? { api_key: key } : {}),
    };
    const done = { onSuccess: onClose };
    if (provider) update.mutate({ id: provider.id, ...common }, done);
    else create.mutate({ kind, ...common }, done);
  };

  const priceField = (which: keyof Price, text: string) => (
    <label className="flex flex-1 flex-col gap-1">
      <span className={label}>{text}</span>
      <input
        className={field}
        type="number"
        min={0}
        step="any"
        inputMode="decimal"
        value={prices[priced]?.[which] ?? ""}
        onChange={(e) =>
          setPrices({
            ...prices,
            [priced]: {
              ...prices[priced],
              [which]:
                e.target.value === "" ? undefined : Number(e.target.value),
            },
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
            onChange={changeKind}
            disabled={Boolean(provider)}
          />
        </div>
        {kind === "anthropic" && (
          <div className="flex flex-col gap-1">
            <span className={label}>인증</span>
            <SelectMenu
              label="인증"
              value={auth}
              options={AUTH_OPTIONS}
              onChange={setAuth}
            />
          </div>
        )}
        {withAnt && <AntSignIn />}
        {URL_KINDS.includes(kind) && !withAnt && (
          <label className="flex flex-col gap-1">
            <span className={label}>주소 (비우면 기본값)</span>
            <input
              className={field}
              value={url}
              inputMode="url"
              placeholder={URL_PLACEHOLDER[kind] ?? "https://…"}
              onChange={(e) => setUrl(e.target.value)}
            />
          </label>
        )}
        {KEY_KINDS.includes(kind) && !withAnt && (
          <label className="flex flex-col gap-1">
            <span className={label}>
              API 키{kind === "strata" ? " (선택)" : ""}
              {provider?.has_key ? " (저장됨, 바꿀 때만 입력)" : ""}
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
        <div className="flex flex-col gap-1">
          <div className="flex items-end justify-between gap-2">
            <span className={label}>기본 모델</span>
            <button
              type="button"
              className={btn.ghost}
              disabled={probe.isPending}
              onClick={() => load(kind)}
            >
              {probe.isPending
                ? "불러오는 중…"
                : probe.data
                  ? "다시 불러오기"
                  : "모델 불러오기"}
            </button>
          </div>
          <ModelField
            label="기본 모델"
            value={model}
            onChange={setModel}
            list={probe.data}
            loading={probe.isPending}
          />
          <span className="break-keep text-[12px] text-meta" aria-live="polite">
            {probe.data && kind === "mlx_local" && !probe.data.models.length
              ? "받아 둔 모델이 없어요. 아래 앱 안 MLX 모델에서 먼저 받아 주세요."
              : probe.data && kind === "strata" && !probe.data.models.length
                ? "켜진 모델이 없어요. Strata에서 모델을 먼저 켜 주세요."
                : `${probe.data ? `모델 ${probe.data.models.length}개를 찾았어요. ` : ""}채팅에서 언제든 다른 모델로 바꿀 수 있어요.`}
          </span>
          <ErrorText error={probe.error} />
        </div>
        {kind === "strata" && (
          <div className="flex flex-col gap-1">
            <span className={label}>생각 깊이</span>
            <SelectMenu
              label="생각 깊이"
              value={effort}
              options={EFFORT_OPTIONS}
              onChange={setEffort}
            />
          </div>
        )}
        <label className="flex flex-col gap-1">
          <span className={label}>이름 (선택)</span>
          <input
            className={field}
            value={name}
            placeholder={kindLabel(kind)}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        {!["mlx_local", "ollama", "strata"].includes(kind) && (
          <div className="flex flex-col gap-2">
            <div className="flex flex-col gap-1">
              <span className={label}>가격을 적을 모델 (비용 계산용)</span>
              <ModelField
                label="가격을 적을 모델"
                value={priced === EVERY ? "" : priced}
                onChange={(id) => setPriced(id || EVERY)}
                list={probe.data}
                loading={probe.isPending}
                top="모든 모델"
              />
            </div>
            <div className="flex gap-4">
              {priceField("input", "입력 가격 ($/100만 토큰)")}
              {priceField("output", "출력 가격 ($/100만 토큰)")}
            </div>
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
            disabled={!model || mutation.isPending}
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
        {kindLabel(provider.kind)} · 기본 {provider.model_id}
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
