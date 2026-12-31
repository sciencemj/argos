import { useState } from "react";
import { useAllowFullAuto, useFullAuto } from "../../api";
import { t } from "../../i18n";
import { ConfirmDialog, card, ErrorText, SectionTitle } from "../../ui";

/** Whether "전부 자동", in which Argos deletes without asking, can be chosen at all. */
export function PermissionSection() {
  const { data } = useFullAuto();
  const allow = useAllowFullAuto();
  const [asking, setAsking] = useState(false);
  return (
    <section
      className={`${card} flex flex-col gap-3 p-5`}
      aria-labelledby="permission"
    >
      <SectionTitle
        id="permission"
        title={t("도구 실행 권한", "Tool permissions")}
        hint={t(
          "묻지 않고 할 일은 스페이스마다 채팅 입력창에서 골라요.",
          "Choose what runs without asking in each space, in the chat's message box.",
        )}
      />
      {data && (
        <label className="flex items-start gap-2 text-[13.5px] text-ink">
          <input
            type="checkbox"
            className="mt-0.5 size-4 shrink-0 accent-[var(--cta)]"
            checked={data.allowed ?? false}
            disabled={allow.isPending}
            onChange={(e) =>
              e.target.checked ? setAsking(true) : allow.mutate(false)
            }
          />
          <span className="flex flex-col">
            {t("‘전부 자동’ 사용 허용", "Allow “Full auto”")}
            <span className="text-[12px] break-keep text-meta">
              {t(
                "할 일과 일정을 묻지 않고 지우는 권한이에요. 꺼져 있으면 잠겨서 고를 수 없고, 끄면 쓰던 곳도 바로 ‘자동 편집’으로 일해요.",
                "Lets agents delete tasks and events without asking. While this is off, it's locked and can't be chosen. Turning it off switches every place that uses it to “Auto edit” right away.",
              )}
            </span>
          </span>
        </label>
      )}
      <ErrorText error={allow.error} />
      <ConfirmDialog
        open={asking}
        title={t("‘전부 자동’을 허용할까요?", "Allow “Full auto”?")}
        message={MEANING}
        confirm={t("허용", "Allow")}
        danger
        onClose={() => setAsking(false)}
        onConfirm={() => allow.mutate(true)}
      />
    </section>
  );
}

const MEANING = t(
  `‘전부 자동’을 고른 스페이스에서는 Argos가 할 일과 일정을 묻지 않고 지워요.

지운 할 일과 일정은 활동의 ‘변경 기록 · 되돌리기’에서 되돌릴 수 있어요. Argos가 캘린더에 올린 일정은 캘린더에서도 지워지고, 되돌려도 캘린더 앱에서 넣은 알림이나 메모는 돌아오지 않아요.

자동화·제안·macOS 단축어로 시작한 일과 바깥 에이전트(MCP)는 지우기 전에 계속 물어요. 웹사이트에서 보내거나 결제하거나 지우는 일도 늘 물어요.

예전에 ‘전부 자동’을 골라 둔 스페이스와 봇은 ‘자동 편집’으로 바뀌어요. 쓰려면 다시 골라 주세요.`,
  `In spaces set to “Full auto”, Argos deletes tasks and events without asking.

You can bring deleted tasks and events back in Activity, under “History · Undo”. Events that Argos put in your calendar are deleted there too, and undoing doesn't bring back alerts or notes you added in the calendar app.

Work started by automations, suggestions or macOS Shortcuts, and outside agents (MCP), still ask before deleting. Sending, paying or deleting on websites always asks too.

Spaces and bots already set to “Full auto” switch to “Auto edit”. To use “Full auto” there, choose it again.`,
);
