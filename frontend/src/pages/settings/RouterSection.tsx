import { useState } from "react";
import {
  type Provider,
  type RouterConfig,
  type Tier,
  useProviders,
  useRouterConfig,
  useSaveRouter,
} from "../../api";
import {
  btn,
  card,
  ErrorText,
  field,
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
  const [model, setModel] = useState<string | undefined>(undefined);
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
        <p className="m-0 text-[12.5px] text-meta">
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
      <p className="m-0 text-[12.5px] text-text-2">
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
              onChange={(id) => put({ provider_id: id === AUTO ? null : id })}
            />
          </div>
          <label className="flex flex-col gap-1">
            <span className={label}>라우터 모델 (비우면 연결의 모델)</span>
            <input
              className={field}
              value={model ?? config.model_id ?? ""}
              placeholder={adapter === "tev" ? "Tev1-0.8B" : ""}
              onChange={(e) => setModel(e.target.value)}
              onBlur={() => {
                if (model === undefined) return;
                put({ model_id: model.trim() || null });
                setModel(undefined);
              }}
            />
          </label>
        </div>
      )}
      <div className="flex flex-col gap-3">
        <span className={label}>단계별 모델</span>
        <div className="grid gap-4 sm:grid-cols-3">
          {TIERS.map(([tier, name]) => (
            <div key={tier} className="flex flex-col gap-1">
              <span className="text-[12.5px] text-text-2">{name}</span>
              <SelectMenu
                label={name}
                value={tiers[tier]?.provider_id ?? AUTO}
                options={providerOptions(providers, "자동")}
                onChange={(id) =>
                  put({
                    tiers: {
                      ...tiers,
                      [tier]: id === AUTO ? null : { provider_id: id },
                    },
                  })
                }
              />
            </div>
          ))}
        </div>
      </div>
      <ErrorText error={save.error} />
    </section>
  );
}
