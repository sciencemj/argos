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
import { t } from "../../i18n";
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
  SectionTitle,
  SelectMenu,
  Skeleton,
} from "../../ui";

type Kind = ProviderInput["kind"];

export const KIND_OPTIONS: Option<Kind>[] = [
  {
    value: "mlx_local",
    label: t("앱 안 MLX", "In-app MLX"),
    hint: t(
      "이 Mac에서 바로 실행 (Tev1·Qwen 등)",
      "Runs right on this Mac (Tev1, Qwen and more)",
    ),
  },
  {
    value: "ollama",
    label: "Ollama",
    hint: t("Ollama 서버 (기본 이 Mac)", "Ollama server (this Mac by default)"),
  },
  {
    value: "strata",
    label: "Strata",
    hint: t(
      "메모리보다 큰 모델 (Inkling·Muse 등)",
      "Models larger than memory (Inkling, Muse and more)",
    ),
  },
  {
    value: "openai",
    label: t("OpenAI 호환", "OpenAI-compatible"),
    hint: t(
      "OpenAI·vLLM·LM Studio 등 주소",
      "OpenAI, vLLM, LM Studio or another address",
    ),
  },
  {
    value: "anthropic",
    label: "Anthropic",
    hint: t("Claude API 키 또는 ant 로그인", "Claude API key or ant sign-in"),
  },
  {
    value: "claude_code",
    label: "Claude Code",
    hint: t(
      "설치된 claude CLI 로그인 사용",
      "Uses the sign-in of the installed claude CLI",
    ),
  },
  {
    value: "codex",
    label: "Codex",
    hint: t(
      "설치된 codex CLI 로그인 사용",
      "Uses the sign-in of the installed codex CLI",
    ),
  },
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
  {
    value: "",
    label: t("모델 기본값", "Model default"),
    hint: t(
      "모델에 따라 아주 오래 걸려요",
      "Can take very long with some models",
    ),
  },
  { value: "none", label: t("생각 안 함", "No thinking") },
  { value: "low", label: t("낮게", "Low") },
  { value: "medium", label: t("보통", "Medium") },
  { value: "high", label: t("높게", "High") },
];

type Auth = "key" | "ant";
const AUTH_OPTIONS: Option<Auth>[] = [
  { value: "key", label: t("API 키", "API key") },
  {
    value: "ant",
    label: t("ant 로그인", "ant sign-in"),
    hint: t("Claude Console 계정", "Claude Console account"),
  },
];

function AntSignIn() {
  const { data: status } = useAntStatus(true);
  const login = useAntLogin();
  if (!status) return null;
  return (
    <div className="flex flex-col items-start gap-1.5">
      {!status.installed ? (
        <p className="m-0 break-keep text-[13.5px] text-text-2">
          {t(
            <>
              Anthropic의 <code>ant</code> CLI를 먼저 설치해 주세요.
            </>,
            <>
              Install Anthropic's <code>ant</code> CLI first.
            </>,
          )}
        </p>
      ) : (
        <>
          <p className="m-0 text-[13.5px] text-text-2" aria-live="polite">
            {status.running
              ? t(
                  "브라우저에서 로그인을 마쳐 주세요…",
                  "Finish the sign-in in your browser…",
                )
              : status.signed_in
                ? t("로그인돼 있어요.", "You're signed in.")
                : status.failed
                  ? t("로그인을 마치지 못했어요.", "The sign-in didn't finish.")
                  : t("아직 로그인하지 않았어요.", "You're not signed in yet.")}
          </p>
          <button
            type="button"
            className={btn.ghost}
            disabled={status.running || login.isPending}
            onClick={() => login.mutate(undefined)}
          >
            {status.signed_in
              ? t("다시 로그인", "Sign in again")
              : t("ant로 로그인", "Sign in with ant")}
          </button>
        </>
      )}
      <span className="break-keep text-[12px] text-meta">
        {t(
          "토큰은 ant가 관리하고 Argos는 저장하지 않아요. 비용은 Console 조직에 청구돼요. Claude Code도 함께 쓰면 이 로그인으로 바뀔 수 있으니, 그럴 땐 Claude Code에서 /login을 다시 해 주세요.",
          "ant manages the token, and Argos doesn't store it. Usage is billed to your Console organization. If you also use Claude Code, it may switch to this sign-in. If it does, run /login in Claude Code again.",
        )}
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
      title={
        provider
          ? t("모델 연결 고치기", "Edit model connection")
          : t("모델 연결 추가", "Add model connection")
      }
    >
      <form onSubmit={submit} className="flex flex-col gap-4">
        <div className="flex flex-col gap-1">
          <span className={label}>{t("종류", "Type")}</span>
          <SelectMenu
            label={t("종류", "Type")}
            value={kind}
            options={KIND_OPTIONS}
            onChange={changeKind}
            disabled={Boolean(provider)}
          />
        </div>
        {kind === "anthropic" && (
          <div className="flex flex-col gap-1">
            <span className={label}>{t("인증", "Authentication")}</span>
            <SelectMenu
              label={t("인증", "Authentication")}
              value={auth}
              options={AUTH_OPTIONS}
              onChange={setAuth}
            />
          </div>
        )}
        {withAnt && <AntSignIn />}
        {URL_KINDS.includes(kind) && !withAnt && (
          <label className="flex flex-col gap-1">
            <span className={label}>
              {t("주소 (비우면 기본값)", "Address (blank for default)")}
            </span>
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
              {t("API 키", "API key")}
              {kind === "strata" ? t(" (선택)", " (optional)") : ""}
              {provider?.has_key
                ? t(
                    " (저장됨, 바꿀 때만 입력)",
                    " (saved, fill in only to change it)",
                  )
                : ""}
            </span>
            <input
              className={field}
              type="password"
              autoComplete="off"
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
            <span className="text-[12px] text-meta">
              {t(
                "키는 macOS 키체인에만 저장돼요.",
                "The key is only stored in the macOS keychain.",
              )}
            </span>
          </label>
        )}
        <div className="flex flex-col gap-1">
          <div className="flex items-end justify-between gap-2">
            <span className={label}>{t("기본 모델", "Default model")}</span>
            <button
              type="button"
              className={btn.ghost}
              disabled={probe.isPending}
              onClick={() => load(kind)}
            >
              {probe.isPending
                ? t("불러오는 중…", "Loading…")
                : probe.data
                  ? t("다시 불러오기", "Reload")
                  : t("모델 불러오기", "Load models")}
            </button>
          </div>
          <ModelField
            label={t("기본 모델", "Default model")}
            value={model}
            onChange={setModel}
            list={probe.data}
            loading={probe.isPending}
          />
          <span className="break-keep text-[12px] text-meta" aria-live="polite">
            {probe.data && kind === "mlx_local" && !probe.data.models.length
              ? t(
                  "받아 둔 모델이 없어요. 아래 앱 안 MLX 모델에서 먼저 받아 주세요.",
                  "No downloaded models. Download one first under In-app MLX models below.",
                )
              : probe.data && kind === "strata" && !probe.data.models.length
                ? t(
                    "켜진 모델이 없어요. Strata에서 모델을 먼저 켜 주세요.",
                    "No model is running. Start one in Strata first.",
                  )
                : (probe.data
                    ? t(
                        `모델 ${probe.data.models.length}개를 찾았어요. `,
                        `Found ${probe.data.models.length} ${probe.data.models.length === 1 ? "model" : "models"}. `,
                      )
                    : "") +
                  t(
                    "채팅에서 언제든 다른 모델로 바꿀 수 있어요.",
                    "You can switch to another model in Chat at any time.",
                  )}
          </span>
          <ErrorText error={probe.error} />
        </div>
        {kind === "strata" && (
          <div className="flex flex-col gap-1">
            <span className={label}>{t("생각 단계", "Thinking level")}</span>
            <SelectMenu
              label={t("생각 단계", "Thinking level")}
              value={effort}
              options={EFFORT_OPTIONS}
              onChange={setEffort}
            />
          </div>
        )}
        <label className="flex flex-col gap-1">
          <span className={label}>{t("이름 (선택)", "Name (optional)")}</span>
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
              <span className={label}>
                {t(
                  "가격을 적을 모델 (비용 계산용)",
                  "Prices apply to (for cost tracking)",
                )}
              </span>
              <ModelField
                label={t("가격을 적을 모델", "Prices apply to")}
                value={priced === EVERY ? "" : priced}
                onChange={(id) => setPriced(id || EVERY)}
                list={probe.data}
                loading={probe.isPending}
                top={t("모든 모델", "All models")}
              />
            </div>
            <div className="flex gap-4">
              {priceField(
                "input",
                t("입력 가격 ($/100만 토큰)", "Input price ($/1M tokens)"),
              )}
              {priceField(
                "output",
                t("출력 가격 ($/100만 토큰)", "Output price ($/1M tokens)"),
              )}
            </div>
          </div>
        )}
        <ErrorText error={mutation.error} />
        <div className="mt-2 flex justify-end gap-2">
          <button type="button" className={btn.ghost} onClick={onClose}>
            {t("취소", "Cancel")}
          </button>
          <button
            type="submit"
            className={btn.cta}
            disabled={!model || mutation.isPending}
          >
            {provider ? t("저장", "Save") : t("추가하기", "Add")}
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
          className={`min-w-0 flex-1 truncate text-[15px] ${provider.enabled ? "text-ink" : "text-meta"} ${t("", "max-md:min-w-full")}`}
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
          {provider.enabled ? t("끄기", "Turn off") : t("켜기", "Turn on")}
        </button>
        <button
          type="button"
          className={btn.ghost}
          onClick={() => setEditing(true)}
        >
          {t("고치기", "Edit")}
        </button>
        <button
          type="button"
          className={btn.ghost}
          onClick={() => setConfirming(true)}
        >
          {t("지우기", "Delete")}
        </button>
      </div>
      <span className="font-mono text-[12px] text-meta">
        {kindLabel(provider.kind)} · {t("기본", "Default:")} {provider.model_id}
        {provider.enabled ? "" : t(" · 꺼짐", " · Off")}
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
        title={t("모델 연결을 지울까요?", "Delete this model connection?")}
        message={t(
          `‘${provider.name}’ 연결과 저장된 API 키를 지워요. 다시 쓰려면 새로 연결해야 해요.`,
          `This deletes the connection “${provider.name}” and its saved API key. To use it again, you'll have to connect it again.`,
        )}
        confirm={t("지우기", "Delete")}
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
      <SectionTitle
        id="providers"
        title={t("모델 연결", "Model connections")}
        action={
          <button
            type="button"
            className={btn.cta}
            onClick={() => setAdding(true)}
          >
            <PlusIcon size={14} />
            {t("추가하기", "Add")}
          </button>
        }
      />
      {isPending ? (
        <Skeleton compact />
      ) : providers.length === 0 ? (
        <Empty>
          {t("아직 연결한 모델이 없어요.", "No models connected yet.")}
        </Empty>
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
