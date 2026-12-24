import {
  type Provider,
  type RouterConfig,
  type Tier,
  useProviders,
  useRouterConfig,
  useSaveRouter,
} from "../../api";
import { ProviderModelField } from "../../modelPicker";
import {
  btn,
  card,
  ErrorText,
  label,
  localityLabel,
  type Option,
  SelectMenu,
} from "../../ui";

type Adapter = NonNullable<RouterConfig["adapter"]>;

const ADAPTERS: [Adapter, string, string][] = [
  ["tev", "Tev1 기본", "작은 라우터 모델(Tev1)이 이 기기에서 고릅니다."],
  ["custom_model", "직접 모델 선택", "연결한 모델 하나를 라우터로 씁니다."],
  ["rule", "규칙 기반", "모델 없이 길이·키워드 규칙으로 고릅니다."],
];

export const TIERS: [Tier, string][] = [
  ["fast_local", "빠른 로컬"],
  ["balanced", "균형"],
  ["strong_cloud", "고성능 클라우드"],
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
      hint: `${p.model_id} · ${localityLabel(p.locality)}${p.enabled ? "" : " · 꺼짐"}`,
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
      <div className="flex flex-col gap-1">
        <h2 id="router" className="m-0 text-[15px] font-medium text-ink">
          라우터
        </h2>
        <p className="m-0 text-[12px] text-meta">
          메시지마다 어느 모델이 답할지 고릅니다. 비공개 스페이스와 민감한
          내용은 항상 로컬 모델로 갑니다.
        </p>
      </div>
      <fieldset className="m-0 flex flex-wrap gap-2 border-0 p-0">
        <legend className="sr-only">라우터 방식</legend>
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
            <span className={label}>라우터 모델 연결</span>
            <SelectMenu
              label="라우터 모델 연결"
              value={config.provider_id ?? AUTO}
              options={providerOptions(
                providers,
                adapter === "tev" ? "자동 (앱 안 MLX)" : "선택하세요",
              )}
              onChange={(id) =>
                put({ provider_id: id === AUTO ? null : id, model_id: null })
              }
            />
          </div>
          {config.provider_id && (
            <div className="flex flex-col gap-1">
              <span className={label}>라우터 모델</span>
              <ProviderModelField
                label="라우터 모델"
                providerId={config.provider_id}
                value={config.model_id ?? ""}
                onChange={(id) => put({ model_id: id || null })}
                top={adapter === "tev" ? "Tev1 기본" : "연결의 기본 모델"}
              />
            </div>
          )}
        </div>
      )}
      <div className="flex flex-col gap-3">
        <span className={label}>단계별 모델</span>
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
                  options={providerOptions(providers, "자동")}
                  onChange={(id) =>
                    point(id === AUTO ? null : { provider_id: id })
                  }
                />
                {target && (
                  <ProviderModelField
                    label={`${name} 모델`}
                    providerId={target.provider_id}
                    value={target.model_id ?? ""}
                    onChange={(id) =>
                      point({
                        provider_id: target.provider_id,
                        model_id: id || null,
                      })
                    }
                    top="연결의 기본 모델"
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
