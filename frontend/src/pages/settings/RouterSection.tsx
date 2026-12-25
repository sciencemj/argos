import {
  type Provider,
  type RouterConfig,
  type Tier,
  useProviders,
  useRouterConfig,
  useSaveRouter,
} from "../../api";
import { t } from "../../i18n";
import { ProviderModelField } from "../../modelPicker";
import {
  btn,
  card,
  ErrorText,
  label,
  localityLabel,
  type Option,
  SectionTitle,
  SelectMenu,
} from "../../ui";

type Adapter = NonNullable<RouterConfig["adapter"]>;

const ADAPTERS: [Adapter, string, string][] = [
  [
    "tev",
    t("Tev1 기본", "Tev1 (default)"),
    t(
      "작은 라우터 모델(Tev1)이 이 기기에서 고릅니다.",
      "A small router model (Tev1) chooses, on this device.",
    ),
  ],
  [
    "custom_model",
    t("직접 모델 선택", "Your own model"),
    t(
      "연결한 모델 하나를 라우터로 씁니다.",
      "One of your connected models works as the router.",
    ),
  ],
  [
    "rule",
    t("규칙 기반", "Rules"),
    t(
      "모델 없이 길이·키워드 규칙으로 고릅니다.",
      "Length and keyword rules choose, without a model.",
    ),
  ],
];

export const TIERS: [Tier, string][] = [
  ["fast_local", t("빠른 로컬", "Fast local")],
  ["balanced", t("균형", "Balanced")],
  ["strong_cloud", t("고성능 클라우드", "Strong cloud")],
];

const AUTO = "auto";

function providerOptions(
  providers: Provider[],
  auto: string,
): Option<string>[] {
  return [
    { value: AUTO, label: auto },
    ...providers.map((p) => ({
      value: p.id,
      label: p.name,
      hint: `${p.model_id} · ${localityLabel(p.locality)}${p.enabled ? "" : t(" · 꺼짐", " · Off")}`,
    })),
  ];
}

export function RouterSection() {
  const { data: config } = useRouterConfig();
  const { data: providers = [] } = useProviders();
  const save = useSaveRouter();
  if (!config) return null;
  const adapter = config.adapter ?? "tev";
  const tiers = config.tiers ?? {};
  const put = (change: Partial<RouterConfig>) =>
    save.mutate({ ...config, ...change });

  return (
    <section
      aria-labelledby="router"
      className={`${card} flex flex-col gap-4 p-5`}
    >
      <SectionTitle
        id="router"
        title={t("라우터", "Router")}
        hint={t(
          "메시지마다 어느 모델이 답할지 고릅니다. 비공개 스페이스와 민감한 내용은 항상 로컬 모델로 갑니다.",
          "Picks the model that answers each message. Private spaces and sensitive content always go to a local model.",
        )}
      />
      <fieldset className="m-0 flex flex-wrap gap-2 border-0 p-0">
        <legend className="sr-only">{t("라우터 방식", "Router type")}</legend>
        {ADAPTERS.map(([value, name, hint]) => (
          <button
            key={value}
            type="button"
            title={hint}
            aria-pressed={adapter === value}
            className={
              adapter === value ? `${btn.outline} bg-inset text-ink` : btn.ghost
            }
            onClick={() => put({ adapter: value })}
          >
            {name}
          </button>
        ))}
      </fieldset>
      <p className="m-0 text-[12px] text-text-2">
        {ADAPTERS.find(([value]) => value === adapter)?.[2]}
      </p>
      {adapter !== "rule" && (
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="flex flex-col gap-1">
            <span className={label}>
              {t("라우터 모델 연결", "Router model connection")}
            </span>
            <SelectMenu
              label={t("라우터 모델 연결", "Router model connection")}
              value={config.provider_id ?? AUTO}
              options={providerOptions(
                providers,
                adapter === "tev"
                  ? t("자동 (앱 안 MLX)", "Auto (in-app MLX)")
                  : t("선택하세요", "Choose one"),
              )}
              onChange={(id) =>
                put({ provider_id: id === AUTO ? null : id, model_id: null })
              }
            />
          </div>
          {config.provider_id && (
            <div className="flex flex-col gap-1">
              <span className={label}>{t("라우터 모델", "Router model")}</span>
              <ProviderModelField
                label={t("라우터 모델", "Router model")}
                providerId={config.provider_id}
                value={config.model_id ?? ""}
                onChange={(id) => put({ model_id: id || null })}
                top={
                  adapter === "tev"
                    ? t("Tev1 기본", "Tev1 (default)")
                    : t("연결의 기본 모델", "The connection's default model")
                }
              />
            </div>
          )}
        </div>
      )}
      <div className="flex flex-col gap-3">
        <span className={label}>{t("단계별 모델", "Model for each tier")}</span>
        <div className="grid gap-4 sm:grid-cols-3">
          {TIERS.map(([tier, name]) => {
            const target = tiers[tier];
            const point = (to: typeof target) =>
              put({ tiers: { ...tiers, [tier]: to } });
            return (
              <div key={tier} className="flex min-w-0 flex-col gap-1">
                <span className="text-[12px] text-text-2">{name}</span>
                <SelectMenu
                  label={name}
                  value={target?.provider_id ?? AUTO}
                  options={providerOptions(providers, t("자동", "Auto"))}
                  onChange={(id) =>
                    point(id === AUTO ? null : { provider_id: id })
                  }
                />
                {target && (
                  <ProviderModelField
                    label={t(`${name} 모델`, `${name} model`)}
                    providerId={target.provider_id}
                    value={target.model_id ?? ""}
                    onChange={(id) =>
                      point({
                        provider_id: target.provider_id,
                        model_id: id || null,
                      })
                    }
                    top={t(
                      "연결의 기본 모델",
                      "The connection's default model",
                    )}
                  />
                )}
              </div>
            );
          })}
        </div>
      </div>
      <ErrorText error={save.error} />
    </section>
  );
}
