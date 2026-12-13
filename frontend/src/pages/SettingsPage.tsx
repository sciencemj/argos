import { useSearchParams } from "react-router";
import { useHealth } from "../api";
import { setThemePref, type ThemePref, useThemePref } from "../theme";
import { btn, card, label, Skeleton } from "../ui";
import { AutomationsSection } from "./settings/AutomationsSection";
import { BackupSection } from "./settings/BackupSection";
import { BudgetSection } from "./settings/BudgetSection";
import { ConnectorsSection } from "./settings/ConnectorsSection";
import { DreamSection } from "./settings/DreamSection";
import { KnowledgeSection } from "./settings/KnowledgeSection";
import { MlxModelsSection } from "./settings/MlxModelsSection";
import { NotificationsSection } from "./settings/NotificationsSection";
import { PerceptionSection } from "./settings/PerceptionSection";
import { ProvidersSection } from "./settings/ProvidersSection";
import { RouterSection } from "./settings/RouterSection";
import { VoiceSection } from "./settings/VoiceSection";

const THEMES: [ThemePref, string][] = [
  ["system", "시스템"],
  ["light", "라이트"],
  ["dark", "다크"],
];

const TABS = [
  ["models", "모델 · 라우터"],
  ["knowledge", "지식 · 커넥터"],
  ["automation", "자동화 · 알림"],
  ["system", "시스템"],
] as const;
type Tab = (typeof TABS)[number][0];

/** Settings in four tabs (?tab=, 모델 · 라우터 first). */
export function SettingsPage() {
  const [params, setParams] = useSearchParams();
  const tab: Tab =
    TABS.find(([id]) => id === params.get("tab"))?.[0] ?? "models";
  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-10 py-10 max-md:px-4 max-md:py-6">
      <h1 className="m-0 text-[28px] font-light tracking-[-0.02em] text-ink">
        설정
      </h1>
      <div
        role="tablist"
        aria-label="설정 분류"
        className="-mx-1 flex gap-1 overflow-x-auto px-1"
      >
        {TABS.map(([id, name]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={
              tab === id ? `${btn.outline} bg-inset text-ink` : btn.ghost
            }
            onClick={() =>
              setParams(id === "models" ? {} : { tab: id }, { replace: true })
            }
          >
            {name}
          </button>
        ))}
      </div>
      {tab === "models" && (
        <>
          <ProvidersSection />
          <MlxModelsSection />
          <VoiceSection />
          <RouterSection />
          <BudgetSection />
        </>
      )}
      {tab === "knowledge" && (
        <>
          <KnowledgeSection />
          <ConnectorsSection />
        </>
      )}
      {tab === "automation" && (
        <>
          <DreamSection />
          <AutomationsSection />
          <NotificationsSection />
        </>
      )}
      {tab === "system" && <SystemTab />}
    </div>
  );
}

function SystemTab() {
  const theme = useThemePref();
  const { data: health, isPending } = useHealth();
  return (
    <>
      <PerceptionSection />
      <BackupSection />
      <fieldset
        className={`${card} m-0 flex flex-wrap gap-2 p-5 pt-3 [&>legend]:float-left [&>legend]:mb-3 [&>legend]:w-full`}
      >
        <legend className={label}>화면 테마</legend>
        {THEMES.map(([value, name]) => (
          <button
            key={value}
            type="button"
            aria-pressed={theme === value}
            className={
              theme === value ? `${btn.outline} bg-inset text-ink` : btn.ghost
            }
            onClick={() => setThemePref(value)}
          >
            {name}
          </button>
        ))}
      </fieldset>
      <section className={`${card} flex flex-col gap-1 p-5`}>
        <span className={label}>버전</span>
        <span className="font-mono text-[13px] text-text-2">
          {isPending ? <Skeleton compact /> : (health?.version ?? "…")}
        </span>
      </section>
    </>
  );
}
