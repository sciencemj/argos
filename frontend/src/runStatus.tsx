import { useEffect, useState } from "react";
import { useRunState } from "./agentStream";
import type { Run } from "./api";
import { t } from "./i18n";

// By the backend's RunState (runtime.py). Any other name shows the general line.
const LABEL: Record<string, string> = {
  loading: t("모델을 불러오는 중…", "Loading the model…"),
  reading: t("대화를 읽는 중…", "Reading the conversation…"),
  thinking: t("생각하는 중…", "Thinking…"),
  tool_prep: t("도구 호출을 준비하는 중…", "Preparing a tool call…"),
  tool: t("도구를 실행하는 중…", "Running a tool…"),
  redo: t("도구 호출을 다시 쓰는 중…", "Rewriting the tool call…"),
  writing: t("답을 쓰는 중…", "Writing the answer…"),
  summarizing: t("앞 대화를 요약하는 중…", "Summarizing earlier messages…"),
};

const elapsed = (seconds: number) =>
  seconds < 60
    ? t(`${seconds}초`, `${seconds} sec`)
    : t(
        `${Math.floor(seconds / 60)}분 ${seconds % 60}초`,
        `${Math.floor(seconds / 60)} min ${seconds % 60} sec`,
      );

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
  let text =
    LABEL[state?.name ?? ""] ?? t("답을 준비하는 중…", "Preparing an answer…");
  if (state?.tool) text += ` · ${toolLabel(state.tool)}`;
  if (run.status === "queued")
    text = t("차례를 기다리는 중…", "Waiting in line…");
  if (run.status === "waiting_approval")
    text = t("승인을 기다리는 중…", "Waiting for your approval…");
  if (run.status === "repeating")
    text = t(
      "같은 말이 반복되어 잠시 멈췄어요.",
      "Paused because the answer repeats itself.",
    );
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
