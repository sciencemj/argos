import { useHealth } from "../api";
import { setThemePref, type ThemePref, useThemePref } from "../theme";
import { btn, card, label } from "../ui";
import { AutomationsSection } from "./settings/AutomationsSection";
import { BackupSection } from "./settings/BackupSection";
import { BudgetSection } from "./settings/BudgetSection";
import { ConnectorsSection } from "./settings/ConnectorsSection";
import { DreamSection } from "./settings/DreamSection";
import { KnowledgeSection } from "./settings/KnowledgeSection";
import { NotificationsSection } from "./settings/NotificationsSection";
import { PerceptionSection } from "./settings/PerceptionSection";
import { ProvidersSection } from "./settings/ProvidersSection";
import { RouterSection } from "./settings/RouterSection";

const THEMES: [ThemePref, string][] = [
  ["system", "시스템"],
  ["light", "라이트"],
  ["dark", "다크"],
];

export function SettingsPage() {
  const theme = useThemePref();
  const { data: health } = useHealth();
  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-10 py-10 max-md:px-4 max-md:py-6">
      <h1 className="m-0 text-[28px] font-light tracking-[-0.02em] text-ink">
        설정
      </h1>
      <ProvidersSection />
      <RouterSection />
      <BudgetSection />
      <DreamSection />
      <KnowledgeSection />
      <ConnectorsSection />
      <AutomationsSection />
      <NotificationsSection />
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
          {health?.version ?? "…"}
        </span>
      </section>
    </div>
  );
}
