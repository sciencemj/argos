import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useICloud, usePendingApprovals, useVaultSettings } from "../api";
import { tr, tt } from "../i18n";
import { CheckIcon } from "../icons";
import type { LinkState } from "../realtime";

const LINK_TEXT: Record<LinkState, string> = {
  open: tr("실시간 연결됨"),
  connecting: tr("연결 중…"),
  closed: tr("연결 끊김 · 다시 시도 중"),
};

export function ago(iso: string | null | undefined, now: number): string {
  if (!iso) return "";
  const minutes = Math.max(0, Math.floor((now - Date.parse(iso)) / 60_000));
  if (minutes < 1) return tr("방금");
  if (minutes < 60) return tt`${minutes}분 전`;
  return tt`${Math.floor(minutes / 60)}시간 전`;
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

/** Bottom bar (Main design): live link, approvals, sync. */
export function StatusBar({ link }: { link: LinkState }) {
  const approvals = usePendingApprovals().data?.length ?? 0;

  const now = useNow(30_000);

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
