import { Link, useSearchParams } from "react-router";
import { useHealth } from "../api";
import { BrowserSection } from "../browserPanel";
import { setThemePref, type ThemePref, useThemePref } from "../theme";
import { card, label, PageHeader, page, Skeleton, segment, Tabs } from "../ui";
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
    <div className={`${page} gap-6 pb-10`}>
      <PageHeader title="설정" />
      <Tabs
        label="설정 분류"
        value={tab}
        tabs={TABS}
        onChange={(id) =>
          setParams(id === "models" ? {} : { tab: id }, { replace: true })
        }
      />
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
      <Link to="/setup" className={`${card} p-5 text-[13.5px] text-ink`}>
        처음 설정 다시 열기
      </Link>
      <BrowserSection />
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
            className={segment(theme === value)}
            onClick={() => setThemePref(value)}
          >
            {name}
          </button>
        ))}
      </fieldset>
      <section className={`${card} flex flex-col gap-1 p-5`}>
        <span className={label}>버전</span>
        <span className="font-mono text-[13.5px] text-text-2">
          {isPending ? <Skeleton compact /> : (health?.version ?? "…")}
        </span>
      </section>
    </>
  );
}
