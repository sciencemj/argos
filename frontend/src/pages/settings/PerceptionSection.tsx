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
import {
  btn,
  card,
  Empty,
  ErrorText,
  field,
  formatTime,
  label,
} from "../../ui";

const SOURCES = [
  { key: "clipboard_enabled", label: "클립보드", hint: "복사한 글" },
  {
    key: "active_window_enabled",
    label: "앞에 있는 앱과 창 제목",
    hint: "창 제목은 손쉬운 사용 권한이 있어야 보여요",
  },
  {
    key: "shortcuts_enabled",
    label: "macOS 단축어 받기",
    hint: "단축어가 보낸 글로 할 일·메모·대화를 만들어요",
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
    ? `curl -X POST ${url} -H "Authorization: Bearer ${token}" -H "Content-Type: application/json" -d '{"text":"읽을 논문 정리","action":"task"}'`
    : "";
  const copy = (what: string, text: string) =>
    navigator.clipboard?.writeText(text).then(
      () => setCopied(what),
      () => setCopied(null),
    );
  return (
    <div className="flex flex-col gap-2 rounded-2xl border border-line-soft p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="grow text-[13px] text-text-2">
          단축어 토큰 {hasToken ? "(저장됨)" : "(없음)"}
        </span>
        <button
          type="button"
          className={btn.outline}
          disabled={rotate.isPending}
          onClick={() => rotate.mutate()}
        >
          {hasToken ? "토큰 바꾸기" : "토큰 만들기"}
        </button>
      </div>
      {token && (
        <>
          <p className="m-0 text-[12.5px] text-warn">
            이 토큰은 지금 한 번만 보여요. 단축어의 "URL 내용 가져오기" 머리글에
            넣어 주세요. 바꾸면 예전 토큰은 바로 못 써요.
          </p>
          <div className="flex items-center gap-2">
            <input
              className={`${field} grow font-mono text-[12px]`}
              readOnly
              aria-label="새 단축어 토큰"
              value={token}
            />
            <button
              type="button"
              className={btn.ghost}
              onClick={() => copy("token", token)}
            >
              {copied === "token" ? "복사함" : "복사"}
            </button>
          </div>
          <pre className="m-0 overflow-x-auto rounded-xl bg-inset p-3 font-mono text-[11.5px] whitespace-pre-wrap break-all text-text-2 select-text">
            {curl}
          </pre>
          <div className="flex justify-end">
            <button
              type="button"
              className={btn.ghost}
              onClick={() => copy("curl", curl)}
            >
              {copied === "curl" ? "복사함" : "curl 복사"}
            </button>
          </div>
          <p className="m-0 text-[12px] text-meta">
            action은 task(할 일), note(메모), ask(#today 대화) 중 하나예요. 이
            Mac이나 내 tailnet에서 온 요청만 받아요.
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
          읽지 않을 앱 (한 줄에 하나, 앱 이름이나 번들 ID)
        </span>
        <textarea
          className={`${field} h-auto min-h-[96px] resize-y py-2 font-mono text-[12px]`}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <span className="text-[12px] text-meta">
        이 앱이 앞에 있으면 클립보드도 읽지 않아요. 비밀번호 관리자는 기본으로
        들어 있어요.
      </span>
      <ErrorText error={update.error} />
      <div className="flex justify-end">
        <button
          type="submit"
          className={btn.outline}
          disabled={update.isPending}
        >
          목록 저장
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
      <h2 id="perception" className="m-0 text-[15px] font-medium text-ink">
        맥락 감지
      </h2>
      <p className="m-0 text-[12.5px] text-meta">
        모두 꺼져 있으면 아무것도 읽지 않아요. 읽은 내용은
        키·토큰·비밀번호·연락처를 가린 뒤 이 Mac에만 두고, 클라우드 모델과
        MCP로는 보내지 않아요.
      </p>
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
            <span className="grow text-[13px] font-medium text-ink">
              최근 감지한 맥락
            </span>
            <button
              type="button"
              className={btn.ghost}
              disabled={!reading || capture.isPending}
              onClick={() => capture.mutate()}
            >
              지금 읽기
            </button>
            <button
              type="button"
              className={btn.ghost}
              disabled={data.recent.length === 0 || clear.isPending}
              onClick={() => clear.mutate()}
            >
              최근 감지 맥락 지우기
            </button>
          </div>
          <ErrorText error={capture.error ?? clear.error} />
          {data.recent.length === 0 ? (
            <Empty>감지한 맥락이 없어요.</Empty>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {data.recent.slice(0, 5).map((item) => (
                <li
                  key={item.at}
                  className="flex flex-col gap-1 rounded-xl bg-inset px-3 py-2 text-[12.5px]"
                >
                  <span className="text-meta">
                    {formatTime(item.at)}
                    {item.blocked
                      ? item.reason === "unknown_app"
                        ? " · 앞에 있는 앱을 알 수 없어 읽지 않음"
                        : " · 제외한 앱이 앞에 있어 읽지 않음"
                      : item.app
                        ? ` · ${item.app}${item.title ? ` — ${item.title}` : ""}`
                        : ""}
                    {item.redacted?.length ? " · 비밀값 가림" : ""}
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
