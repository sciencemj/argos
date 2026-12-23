import { useState } from "react";
import { Link } from "react-router";
import { useHealth, useProviders, useSpaces } from "./api";
import { CheckIcon } from "./icons";
import { btn, card } from "./ui";

const DISMISSED = "argos.firstRunDone";

/** Today's short setup list until a model and a space of the user's own exist; 건너뛰기
 * hides it on this device. */
export function FirstRun() {
  const [dismissed, setDismissed] = useState(() =>
    Boolean(localStorage.getItem(DISMISSED)),
  );
  const { data: providers } = useProviders();
  const { data: spaces } = useSpaces();
  const { data: health } = useHealth();
  if (dismissed || !providers || !spaces) return null;
  const model = providers.some((p) => p.enabled);
  const space = spaces.some(
    (s) => s.kind !== "system" && s.kind !== "personal",
  );
  const legacy = health?.legacy_db ?? false;
  if (model && space && !legacy) return null;

  const steps: { label: string; to?: string; done?: boolean; hint?: string }[] =
    [
      { label: "모델 연결", to: "/settings", done: model },
      {
        label: "첫 스페이스 만들기",
        done: space,
        hint: "사이드바의 스페이스 옆 +",
      },
      { label: "캘린더 · LMS 연결", to: "/settings?tab=knowledge" },
      { label: "알림 켜기", to: "/settings?tab=automation" },
    ];
  return (
    <section
      aria-label="처음 설정"
      className={`${card} flex flex-col gap-3 px-5 py-4 text-[13.5px]`}
    >
      {legacy && (
        <p className="m-0 break-keep text-text">
          v0.3 데이터는 그대로 있어요(argos.db). 새 버전은 빈 상태로 시작하고,
          가져오기는 아직 없어요.
        </p>
      )}
      <ol className="m-0 flex list-none flex-col gap-1.5 p-0">
        {steps.map((step) => (
          <li key={step.label} className="flex items-center gap-2">
            <span className="inline-flex size-4 items-center justify-center text-ink">
              {step.done ? <CheckIcon size={13} /> : "·"}
            </span>
            {step.to && !step.done ? (
              <Link to={step.to} className="underline underline-offset-4">
                {step.label}
              </Link>
            ) : (
              <span className={step.done ? "text-meta line-through" : ""}>
                {step.label}
              </span>
            )}
            {step.hint && !step.done && (
              <span className="text-meta">{step.hint}</span>
            )}
          </li>
        ))}
      </ol>
      <button
        type="button"
        className={`${btn.ghost} self-end`}
        onClick={() => {
          localStorage.setItem(DISMISSED, "1");
          setDismissed(true);
        }}
      >
        건너뛰기
      </button>
    </section>
  );
}
