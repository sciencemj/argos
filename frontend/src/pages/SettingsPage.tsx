import { useEffect } from "react";
import { Link, useSearchParams } from "react-router";
import { useHealth } from "../api";
import { BrowserSection } from "../browserPanel";
import { t } from "../i18n";
import { LANGUAGE_TITLE, LanguageChoice } from "../language";
import { type Look, setLook, useLookPref } from "../look";
import { setThemePref, type ThemePref, useThemePref } from "../theme";
import {
  btn,
  card,
  PageHeader,
  page,
  SectionTitle,
  Skeleton,
  segment,
  TabPanel,
  Tabs,
  usePageName,
} from "../ui";
import { AutomationsSection } from "./settings/AutomationsSection";
import { BackupSection } from "./settings/BackupSection";
import { BudgetSection } from "./settings/BudgetSection";
import { ConnectorsSection } from "./settings/ConnectorsSection";
import { DreamSection } from "./settings/DreamSection";
import { KnowledgeSection } from "./settings/KnowledgeSection";
import { MemorySection } from "./settings/MemorySection";
import { MlxModelsSection } from "./settings/MlxModelsSection";
import { NotificationsSection } from "./settings/NotificationsSection";
import { PerceptionSection } from "./settings/PerceptionSection";
import { PermissionSection } from "./settings/PermissionSection";
import { ProvidersSection } from "./settings/ProvidersSection";
import { RouterSection } from "./settings/RouterSection";
import { VoiceSection } from "./settings/VoiceSection";

const THEMES: [ThemePref, string][] = [
  ["system", t("시스템", "System")],
  ["light", t("라이트", "Light")],
  ["dark", t("다크", "Dark")],
];

const LOOKS: [Look, string][] = [
  ["default", t("기본", "Default")],
  ["glass", t("리퀴드 글라스", "Liquid Glass")],
];

const TABS = [
  ["models", t("모델 · 라우터", "Models")],
  ["knowledge", t("지식 · 커넥터", "Knowledge")],
  ["automation", t("자동화 · 알림", "Automation")],
  ["system", t("시스템", "System")],
] as const;
type Tab = (typeof TABS)[number][0];

const KEY = "argos.settings-tab";
const lastTab = () => {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
};

/** Settings in four tabs: ?tab=, else the one last seen on this device, else 모델 · 라우터. */
export function SettingsPage() {
  usePageName(t("설정", "Settings"));
  const [params, setParams] = useSearchParams();
  const known = (tab: string | null) => TABS.find(([id]) => id === tab)?.[0];
  const tab: Tab = known(params.get("tab")) ?? known(lastTab()) ?? "models";
  useEffect(() => {
    try {
      localStorage.setItem(KEY, tab);
    } catch {
      // No storage: settings open on the first tab.
    }
  }, [tab]);
  return (
    <div className={`${page} gap-6 pb-10`}>
      <PageHeader title={t("설정", "Settings")} />
      <Tabs
        label={t("설정 분류", "Settings sections")}
        value={tab}
        tabs={TABS}
        panel="settings-panel"
        onChange={(id) => setParams({ tab: id }, { replace: true })}
      />
      <TabPanel id="settings-panel" tab={tab}>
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
            <MemorySection />
            <ConnectorsSection />
          </>
        )}
        {tab === "automation" && (
          <>
            <PermissionSection />
            <DreamSection />
            <AutomationsSection />
            <NotificationsSection />
          </>
        )}
        {tab === "system" && <SystemTab />}
      </TabPanel>
    </div>
  );
}

function SystemTab() {
  const theme = useThemePref();
  const look = useLookPref();
  const { data: health, isPending } = useHealth();
  return (
    <>
      <section className={`${card} p-5`} aria-labelledby="setup">
        <SectionTitle
          id="setup"
          title={t("처음 설정", "Setup")}
          action={
            <Link to="/setup" className={btn.outline}>
              {t("다시 열기", "Open again")}
            </Link>
          }
          hint={t(
            "처음 켰을 때의 안내를 다시 볼 수 있어요.",
            "See the first-run guide again.",
          )}
        />
      </section>
      <BrowserSection />
      <PerceptionSection />
      <BackupSection />
      <section
        className={`${card} flex flex-col gap-3 p-5`}
        aria-labelledby="language"
      >
        <SectionTitle id="language" title={LANGUAGE_TITLE} />
        <LanguageChoice />
      </section>
      <section
        className={`${card} flex flex-col gap-3 p-5`}
        aria-labelledby="theme"
      >
        <SectionTitle id="theme" title={t("화면 테마", "Theme")} />
        <fieldset
          aria-labelledby="theme"
          className="m-0 flex flex-wrap gap-2 border-0 p-0"
        >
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
      </section>
      <section
        className={`${card} flex flex-col gap-3 p-5`}
        aria-labelledby="look"
      >
        <SectionTitle
          id="look"
          title={t("화면 스타일", "Style")}
          hint={t(
            "리퀴드 글라스는 사이드바, 입력창, 메뉴를 내용이 비치는 유리로 그려요.",
            "Liquid Glass draws the sidebar, message box and menus as glass that lets content show through.",
          )}
        />
        <fieldset
          aria-labelledby="look"
          className="m-0 flex flex-wrap gap-2 border-0 p-0"
        >
          {LOOKS.map(([value, name]) => (
            <button
              key={value}
              type="button"
              aria-pressed={look === value}
              className={segment(look === value)}
              onClick={() => setLook(value)}
            >
              {name}
            </button>
          ))}
        </fieldset>
      </section>
      <section
        className={`${card} flex flex-col gap-3 p-5`}
        aria-labelledby="version"
      >
        <SectionTitle id="version" title={t("버전", "Version")} />
        <span className="font-mono text-[13.5px] text-text-2">
          {isPending ? <Skeleton compact /> : (health?.version ?? "…")}
        </span>
      </section>
    </>
  );
}
