import { useHealth, useJobs } from "../api";
import { useRealtimeStatus } from "../realtime";

const STATUS = {
  open: "● 실시간 연결됨",
  connecting: "○ 연결 중…",
  closed: "○ 연결 끊김 · 다시 연결 중",
} as const;

/** 32px status bar: realtime connection, running jobs, version. */
export function StatusBar({ className = "" }: { className?: string }) {
  const status = useRealtimeStatus();
  const { data: jobs = [] } = useJobs();
  const { data: health } = useHealth();
  // Timers (e.g. the MLX idle unload) always run; they are not work in progress.
  const running = jobs.filter(
    (j) => j.status === "running" && j.kind !== "timer",
  ).length;
  return (
    <footer
      className={`flex items-center gap-4 border-t border-line-soft bg-rail px-[18px] font-mono text-[11.5px] text-text-3 ${className}`}
    >
      <span role="status" className={status === "open" ? "" : "text-meta"}>
        {STATUS[status]}
      </span>
      <span>작업 {running}개 실행 중</span>
      <span className="ml-auto">{health ? `Argos ${health.version}` : ""}</span>
    </footer>
  );
}
