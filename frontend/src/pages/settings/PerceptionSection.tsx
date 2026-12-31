import { type FormEvent, useEffect, useState } from "react";
import {
  basePath,
  type Perception,
  type PerceptionConfig,
  useCapturePerception,
  useClearPerception,
  usePerception,
  useRotateShortcutToken,
  useUpdatePerception,
} from "../../api";
import { t } from "../../i18n";
import {
  btn,
  card,
  Empty,
  ErrorText,
  field,
  formatTime,
  label,
  SectionTitle,
} from "../../ui";

const SOURCES = [
  {
    key: "clipboard_enabled",
    label: t("클립보드", "Clipboard"),
    hint: t("복사한 글", "Text you copy"),
  },
  {
    key: "active_window_enabled",
    label: t("앞에 있는 앱과 창 제목", "App in front and its window title"),
    hint: t(
      "창 제목은 손쉬운 사용 권한이 있어야 보여요",
      "Window titles need the Accessibility permission",
    ),
  },
  {
    key: "shortcuts_enabled",
    label: t("macOS 단축어 받기", "Accept macOS Shortcuts"),
    hint: t(
      "단축어가 보낸 글로 할 일·메모·대화를 만들어요",
      "Text sent by a shortcut becomes a task, a note or a conversation",
    ),
  },
] as const;

const config = (p: Perception): PerceptionConfig => ({
  clipboard_enabled: p.clipboard_enabled,
  active_window_enabled: p.active_window_enabled,
  shortcuts_enabled: p.shortcuts_enabled,
  denylist: p.denylist,
});

function ShortcutToken({ hasToken }: { hasToken: boolean }) {
  const rotate = useRotateShortcutToken();
  const [copied, setCopied] = useState<string | null>(null);
  const token = rotate.data?.token;
  const url = `${location.origin}${basePath}/api/v1/perception/shortcut`;
  const curl = token
    ? `curl -X POST ${url} -H "Authorization: Bearer ${token}" -H "Content-Type: application/json" -d '{"text":"${t("읽을 논문 정리", "Sort my reading list")}","action":"task"}'`
    : "";
  const copy = (what: string, text: string) =>
    navigator.clipboard?.writeText(text).then(
      () => setCopied(what),
      () => setCopied(null),
    );
  return (
    <div className="flex flex-col gap-2 rounded-2xl border border-line-soft p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="grow text-[13.5px] text-text-2">
          {hasToken
            ? t("단축어 토큰 (저장됨)", "Shortcut token (saved)")
            : t("단축어 토큰 (없음)", "Shortcut token (none)")}
        </span>
        <button
          type="button"
          className={btn.outline}
          disabled={rotate.isPending}
          onClick={() => rotate.mutate()}
        >
          {hasToken
            ? t("토큰 바꾸기", "Replace token")
            : t("토큰 만들기", "Create token")}
        </button>
      </div>
      {token && (
        <>
          <p className="m-0 text-[12px] text-warn">
            {t(
              '이 토큰은 지금 한 번만 보여요. 단축어의 "URL 내용 가져오기" 머리글에 넣어 주세요. 바꾸면 예전 토큰은 바로 못 써요.',
              "This token is only shown once. Put it in the headers of the “Get Contents of URL” action in Shortcuts. If you replace it, the old token stops working right away.",
            )}
          </p>
          <div className="flex items-center gap-2">
            <input
              className={`${field} grow font-mono text-[12px]`}
              readOnly
              aria-label={t("새 단축어 토큰", "New shortcut token")}
              value={token}
            />
            <button
              type="button"
              className={btn.ghost}
              onClick={() => copy("token", token)}
            >
              {copied === "token" ? t("복사함", "Copied") : t("복사", "Copy")}
            </button>
          </div>
          <pre className="m-0 overflow-x-auto rounded-xl bg-inset p-3 font-mono text-[12px] whitespace-pre-wrap break-all text-text-2 select-text">
            {curl}
          </pre>
          <div className="flex justify-end">
            <button
              type="button"
              className={btn.ghost}
              onClick={() => copy("curl", curl)}
            >
              {copied === "curl"
                ? t("복사함", "Copied")
                : t("curl 복사", "Copy curl")}
            </button>
          </div>
          <p className="m-0 text-[12px] text-meta">
            {t(
              "action은 task(할 일), note(메모), ask(#today 대화) 중 하나예요. 이 Mac이나 내 tailnet에서 온 요청만 받아요.",
              "action is one of task, note or ask (a conversation in #today). Only requests from this Mac or your tailnet are accepted.",
            )}
          </p>
        </>
      )}
      <ErrorText error={rotate.error} />
    </div>
  );
}

function Denylist({ current }: { current: Perception }) {
  const update = useUpdatePerception();
  const [text, setText] = useState((current.denylist ?? []).join("\n"));
  useEffect(
    () => setText((current.denylist ?? []).join("\n")),
    [current.denylist],
  );
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const denylist = [
      ...new Set(
        text
          .split("\n")
          .map((l) => l.trim())
          .filter(Boolean),
      ),
    ];
    update.mutate({ ...config(current), denylist });
  };
  return (
    <form className="flex flex-col gap-1" onSubmit={submit}>
      <label className="flex flex-col gap-1">
        <span className={label}>
          {t(
            "읽지 않을 앱 (한 줄에 하나, 앱 이름이나 번들 ID)",
            "Apps not to read (one per line, app name or bundle ID)",
          )}
        </span>
        <textarea
          className={`${field} h-auto min-h-[96px] resize-y py-2 font-mono text-[12px]`}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <span className="text-[12px] text-meta">
        {t(
          "이 앱이 앞에 있으면 클립보드도 읽지 않아요. 비밀번호 관리자는 기본으로 들어 있어요.",
          "While one of these apps is in front, the clipboard isn't read either. Password managers are on the list by default.",
        )}
      </span>
      <ErrorText error={update.error} />
      <div className="flex justify-end">
        <button
          type="submit"
          className={btn.outline}
          disabled={update.isPending}
        >
          {t("목록 저장", "Save list")}
        </button>
      </div>
    </form>
  );
}

/** Opt-in OS context: every source starts off; what is read is redacted and stays local. */
export function PerceptionSection() {
  const { data, error } = usePerception();
  const update = useUpdatePerception();
  const capture = useCapturePerception();
  const clear = useClearPerception();
  const reading =
    data && (data.clipboard_enabled || data.active_window_enabled);
  return (
    <section
      className={`${card} flex flex-col gap-3 p-5`}
      aria-labelledby="perception"
    >
      <SectionTitle
        id="perception"
        title={t("맥락 감지", "Context sensing")}
        hint={t(
          "모두 꺼져 있으면 아무것도 읽지 않아요. 읽은 내용은 키·토큰·비밀번호·연락처를 가린 뒤 이 Mac에만 두고, 클라우드 모델과 MCP로는 보내지 않아요.",
          "With everything off, nothing is read. What is read stays on this Mac, with keys, tokens, passwords and contact details masked, and is never sent to cloud models or MCP.",
        )}
      />
      <ErrorText error={error} />
      {data && (
        <>
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {SOURCES.map((s) => (
              <li key={s.key}>
                <label className="flex items-start gap-2 text-[13.5px] text-ink">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4 shrink-0 accent-[var(--cta)]"
                    checked={data[s.key]}
                    disabled={update.isPending}
                    onChange={(e) =>
                      update.mutate({
                        ...config(data),
                        [s.key]: e.target.checked,
                      })
                    }
                  />
                  <span className="flex flex-col">
                    {s.label}
                    <span className="text-[12px] text-meta">{s.hint}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <ErrorText error={update.error} />
          {data.shortcuts_enabled && (
            <ShortcutToken hasToken={data.has_token} />
          )}
          <Denylist current={data} />
          <div className="flex flex-wrap items-center gap-2 border-t border-line-soft pt-3">
            <span className="grow text-[13.5px] font-medium text-ink">
              {t("최근 감지한 맥락", "Recent context")}
            </span>
            <button
              type="button"
              className={btn.ghost}
              disabled={!reading || capture.isPending}
              onClick={() => capture.mutate()}
            >
              {t("지금 읽기", "Read now")}
            </button>
            <button
              type="button"
              className={btn.ghost}
              disabled={data.recent.length === 0 || clear.isPending}
              onClick={() => clear.mutate()}
            >
              {t("최근 감지한 맥락 지우기", "Clear recent context")}
            </button>
          </div>
          <ErrorText error={capture.error ?? clear.error} />
          {data.recent.length === 0 ? (
            <Empty>{t("감지한 맥락이 없어요.", "No recent context.")}</Empty>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {data.recent.slice(0, 5).map((item) => (
                <li
                  key={item.at}
                  className="flex flex-col gap-1 rounded-xl bg-inset px-3 py-2 text-[12px]"
                >
                  <span className="text-meta">
                    {formatTime(item.at)}
                    {item.blocked
                      ? item.reason === "unknown_app"
                        ? t(
                            " · 앞에 있는 앱을 알 수 없어 읽지 않음",
                            " · Not read: the app in front is unknown",
                          )
                        : t(
                            " · 제외한 앱이 앞에 있어 읽지 않음",
                            " · Not read: an excluded app was in front",
                          )
                      : item.app
                        ? ` · ${item.app}${item.title ? ` — ${item.title}` : ""}`
                        : ""}
                    {item.redacted?.length
                      ? t(" · 비밀값 가림", " · Secrets masked")
                      : ""}
                  </span>
                  {item.clipboard && (
                    <span className="line-clamp-3 whitespace-pre-wrap text-text-2 select-text">
                      {item.clipboard}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
