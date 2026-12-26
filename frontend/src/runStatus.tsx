import { useEffect, useState } from "react";
import { useRunState } from "./agentStream";
import type { Run } from "./api";

// By the backend's RunState (runtime.py). Any other name shows the general line.
const LABEL: Record<string, string> = {
  loading: "모델을 불러오는 중…",
  reading: "대화를 읽는 중…",
  thinking: "생각하는 중…",
  tool_prep: "도구 호출을 준비하는 중…",
  tool: "도구를 실행하는 중…",
  redo: "도구 호출을 다시 쓰는 중…",
  writing: "답을 쓰는 중…",
  summarizing: "앞 대화를 요약하는 중…",
};

const elapsed = (seconds: number) =>
  seconds < 60
    ? `${seconds}초`
    : `${Math.floor(seconds / 60)}분 ${seconds % 60}초`;

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  // Hidden from screen readers: the line would be read out again every second.
  return (
    <span aria-hidden="true" className="tabular-nums">
      {" "}
      {elapsed(seconds)}
    </span>
  );
}

/** One line under a running answer: what the model is doing now. */
export function RunStatus({
  run,
  toolLabel,
}: {
  run: Run;
  toolLabel: (name?: string | null) => string;
}) {
  const state = useRunState(run.id);
  let text = LABEL[state?.name ?? ""] ?? "답을 준비하는 중…";
  if (state?.tool) text += ` · ${toolLabel(state.tool)}`;
  if (run.status === "queued") text = "차례를 기다리는 중…";
  if (run.status === "waiting_approval") text = "승인을 기다리는 중…";
  if (run.status === "repeating") text = "같은 말이 반복되어 잠시 멈췄어요.";
  return (
    <p
      className="working-text m-0 self-start text-[13.5px] text-meta"
      aria-live="polite"
    >
      {text}
      {run.status === "running" && state?.name === "thinking" && (
        <Elapsed key={state.since} since={state.since} />
      )}
    </p>
  );
}
