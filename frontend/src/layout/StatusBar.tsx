import { useEffect, useState } from "react";
import { Link } from "react-router";
import { AgentAvatar, agentInfo } from "../agents";
import {
  type ProviderUsage,
  useAgentSettings,
  useICloud,
  usePendingApprovals,
  useUsage,
  useVaultSettings,
} from "../api";
import { tr, tt } from "../i18n";
import { CheckIcon } from "../icons";
import type { LinkState } from "../realtime";

const LINK_TEXT: Record<LinkState, string> = {
  open: tr("실시간 연결됨"),
  connecting: tr("연결 중…"),
  closed: tr("연결 끊김 · 다시 시도 중"),
};

/** "4d15h" / "2h13m" / "38m" until `iso`; null once it has passed. */
export function until(
  iso: string | null | undefined,
  now: number,
): string | null {
  if (!iso) return null;
  const minutes = Math.floor((Date.parse(iso) - now) / 60_000);
  if (minutes < 0) return null;
  if (minutes >= 48 * 60) {
    return `${Math.floor(minutes / 1440)}d${Math.floor((minutes % 1440) / 60)}h`;
  }
  return minutes >= 60
    ? `${Math.floor(minutes / 60)}h${minutes % 60}m`
    : `${minutes}m`;
}

export function ago(iso: string | null | undefined, now: number): string {
  if (!iso) return "";
  const minutes = Math.max(0, Math.floor((now - Date.parse(iso)) / 60_000));
  if (minutes < 1) return tr("방금");
  if (minutes < 60) return tt`${minutes}분 전`;
  return tt`${Math.floor(minutes / 60)}시간 전`;
}

const tone = (pct: number) =>
  pct >= 90 ? "var(--danger)" : pct >= 70 ? "var(--warn)" : undefined;

/** A window counts only until it resets (PLAN Phase 9: a passed reset shows "—"). */
function current(p: ProviderUsage | undefined, name: string, now: number) {
  const w = p?.windows.find((x) => x.name === name);
  if (!w || (w.resets_at && Date.parse(w.resets_at) <= now)) return null;
  return w;
}

const PROVIDER_AGENT: Record<string, string> = {
  claude: "claude",
  codex: "codex",
};

function UsageSlot({ usage, now }: { usage: ProviderUsage; now: number }) {
  const agent = agentInfo(PROVIDER_AGENT[usage.provider]);
  const five = current(usage, "5h", now);
  const week = current(usage, "7d", now);
  if (!five && !week) {
    return (
      <span
        className="flex items-center gap-[7px]"
        title={usage.message ?? undefined}
      >
        <span className="font-medium" style={{ color: agent.text }}>
          {agent.name}
        </span>
        —
      </span>
    );
  }
  const reset = until(five?.resets_at, now);
  return (
    <span className="flex items-center gap-[7px]">
      <span className="font-medium" style={{ color: agent.text }}>
        {agent.name}
      </span>
      {five && (
        <>
          <span>5h</span>
          <span className="flex h-[3px] w-9 overflow-hidden rounded-sm bg-line">
            <span
              className="bg-step-4"
              style={{
                width: `${Math.min(100, five.used_percent)}%`,
                background: tone(five.used_percent),
              }}
            />
          </span>
          <span
            className={five.used_percent >= 70 ? "font-medium" : "text-ink"}
            style={{ color: tone(five.used_percent) }}
          >
            {Math.round(five.used_percent)}%
          </span>
        </>
      )}
      <span>
        {[reset && `⏱${reset}`, week && `7d ${Math.round(week.used_percent)}%`]
          .filter(Boolean)
          .join(" · ")}
      </span>
    </span>
  );
}

/** Sync health: the newest of calendar and vault syncs, or the first error. */
function SyncSlot({ now }: { now: number }) {
  const icloud = useICloud().data;
  const vault = useVaultSettings().data;
  const parts = [
    icloud?.connected
      ? {
          name: tr("캘린더"),
          at: icloud.status.last_sync_at,
          error: icloud.status.last_error,
        }
      : null,
    vault?.path
      ? {
          name: tr("볼트"),
          at: vault.status.last_run_at,
          error: vault.status.last_error,
        }
      : null,
  ].filter((x) => x !== null);
  if (parts.length === 0) return null;
  const failed = parts.find((p) => p.error);
  const latest = parts
    .map((p) => p.at)
    .filter(Boolean)
    .sort()
    .at(-1);
  const detail = parts
    .map((p) => `${p.name}: ${p.error ?? (p.at ? ago(p.at, now) : tr("아직"))}`)
    .join("\n");
  return (
    <Link
      to="/settings?tab=integrations"
      title={detail}
      className={`flex items-center gap-1.5 hover:underline ${failed ? "text-danger" : ""}`}
    >
      {failed ? (
        tt`${failed.name} 동기화 오류`
      ) : (
        <>
          <CheckIcon size={12} />
          {tr("동기화") + " "}
          {latest ? ago(latest, now) : tr("대기")}
        </>
      )}
    </Link>
  );
}

function useNow(ms: number) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(timer);
  }, [ms]);
  return now;
}

/** Bottom bar (Main design): default agent, plan usage, approvals, sync, theme. */
export function StatusBar({ link }: { link: LinkState }) {
  const approvals = usePendingApprovals().data?.length ?? 0;

  const now = useNow(30_000);
  const usage = useUsage().data;
  const defaultAgent = useAgentSettings().data?.default_agent;
  const divider = <span className="h-3 w-px bg-line" aria-hidden="true" />;

  return (
    <footer className="relative col-span-full flex min-w-0 items-center gap-4 border-t border-line-soft bg-rail px-[18px] font-mono text-[11.5px] whitespace-nowrap text-text-3">
      <span
        className="flex items-center gap-1.5"
        role="status"
        title={LINK_TEXT[link]}
        aria-label={LINK_TEXT[link]}
      >
        <span
          className={`size-1.5 rounded-full ${link === "open" ? "bg-step-4" : "bg-danger"}`}
          aria-hidden="true"
        />
        {link !== "open" && (
          <span className={link === "closed" ? "text-danger" : undefined}>
            {LINK_TEXT[link]}
          </span>
        )}
      </span>
      {defaultAgent && (
        <span className="flex items-center gap-[7px]">
          <AgentAvatar id={defaultAgent} size={16} />
          <span
            className="font-medium"
            style={{ color: agentInfo(defaultAgent).text }}
          >
            {agentInfo(defaultAgent).name}
          </span>
          <span>{tr("기본")}</span>
        </span>
      )}
      {usage && (
        <>
          {divider}
          {/* A shortcut to the one detail view (Settings → 에이전트 사용량). */}
          <Link
            to="/settings#usage"
            aria-label={tr("사용량 자세히 보기")}
            className="flex cursor-pointer items-center gap-4 text-text-3 hover:text-ink"
          >
            {usage.providers.map((p, i) => (
              <span key={p.provider} className="flex items-center gap-4">
                {i > 0 && divider}
                <UsageSlot usage={p} now={now} />
              </span>
            ))}
          </Link>
        </>
      )}
      <span className="grow" />
      {approvals > 0 && (
        <>
          <Link to="/approvals" className="text-danger hover:underline">
            {tr("승인 대기") + " "}
            {approvals}
          </Link>
          <span className="h-3 w-px bg-line" />
        </>
      )}
      <SyncSlot now={now} />
    </footer>
  );
}
