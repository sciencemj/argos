import {
  type KeyboardEvent,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { useMatch, useNavigate } from "react-router";
import {
  type CommandResult,
  type SearchHit,
  useCommandPreview,
  useRunCommand,
  useSpaces,
} from "./api";
import { hideQuickWindow, openMainWindow } from "./desktop";
import { setThemePref, type ThemePref } from "./theme";
import { Chip, ErrorText, popover } from "./ui";

// One open/closed state for the app: the shortcut, the sidebar button and the phone header.
let open = false;
const listeners = new Set<() => void>();

export function setCommandBar(next: boolean) {
  open = next;
  for (const l of listeners) l();
}

function useCommandBarOpen(): boolean {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => open,
  );
}

/** ⌘K / Ctrl+K and ⌘⇧Space open the bar from anywhere. */
export function useCommandShortcut() {
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      const mod = event.metaKey || event.ctrlKey;
      const k = mod && event.key.toLowerCase() === "k";
      const space = mod && event.shiftKey && event.code === "Space";
      if (k || space) {
        event.preventDefault();
        setCommandBar(!open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}

type Item = {
  id: string;
  label: string;
  hint?: string;
  tag: string;
  run: () => void;
};

const HIT_TAG: Record<SearchHit["kind"], string> = {
  space: "스페이스",
  bot: "봇",
  task: "할 일",
  event: "일정",
  memory: "기억",
};

/** Debounced text for the server search (no request per keystroke). */
function useSettled(text: string, ms = 150): string {
  const [value, setValue] = useState(text);
  useEffect(() => {
    const timer = setTimeout(() => setValue(text), ms);
    return () => clearTimeout(timer);
  }, [text, ms]);
  return value;
}

/** The OS shell: search, quick actions, slash commands and "ask Argos". */
export function CommandBar() {
  const isOpen = useCommandBarOpen();
  if (!isOpen) return null;
  return <Bar />;
}

/** The desktop app's quick window (⌘⇧Space): the same bar alone on a see-through
 * window; leaving hides the window and results open in the main window. */
export function QuickCommand() {
  const [shown, setShown] = useState(0);
  useEffect(() => {
    for (const el of [document.documentElement, document.body])
      el.style.background = "transparent";
    // The window is reused: a fresh bar every time it comes back.
    // lib.rs dispatches argos:quick-show each time it shows the window.
    const onShow = () => setShown((n) => n + 1);
    window.addEventListener("argos:quick-show", onShow);
    return () => window.removeEventListener("argos:quick-show", onShow);
  }, []);
  return (
    <Bar
      key={shown}
      quick={{ close: () => void hideQuickWindow(), go: openMainWindow }}
    />
  );
}

type Quick = { close: () => void; go: (to: string) => void };

function Bar({ quick }: { quick?: Quick }) {
  const navigate = useNavigate();
  const match = useMatch("/s/:spaceId/*");
  const { data: spaces = [] } = useSpaces();
  const todayId = spaces.find((s) => s.kind === "system")?.id;
  const spaceId = match?.params.spaceId;
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const settled = useSettled(text.trim());
  const preview = useCommandPreview(settled, spaceId);
  const runCommand = useRunCommand();
  const input = useRef<HTMLInputElement>(null);
  const slash = text.trimStart().startsWith("/");

  useEffect(() => input.current?.focus(), []);

  const close = quick?.close ?? (() => setCommandBar(false));
  const theme = (pref: ThemePref) => {
    setThemePref(pref);
    close();
  };
  const go = (to: string) => {
    close();
    if (quick) quick.go(to);
    else navigate(to);
  };
  /** A space's page, or 오늘 for #today. */
  const spacePath = (id?: string | null, tab?: string) =>
    !id || id === todayId ? "/today" : `/s/${id}${tab ? `?tab=${tab}` : ""}`;

  const finish = (result: CommandResult) => {
    const created = result.created;
    if (result.kind === "agent") return go(spacePath(result.space_id));
    if (created?.object_type === "space") return go(`/s/${created.id}`);
    if (created?.object_type === "task")
      return go(spacePath(created.space_id, "tasks"));
    if (created?.object_type === "event")
      return go(spacePath(created.space_id, "events"));
    go(spacePath(spaceId, "memories"));
  };
  const busy = runCommand.isPending;
  const run = (value = text) => {
    if (busy) return; // one command at a time: no double create on a second Enter
    runCommand.mutate({ text: value.trim(), spaceId }, { onSuccess: finish });
  };
  const fill = (value: string) => {
    setText(value);
    input.current?.focus();
  };

  const actions: Item[] = [
    {
      id: "a-task",
      label: "할 일 만들기",
      hint: "/task 제목 내일 14:00",
      tag: "명령",
      run: () => fill("/task "),
    },
    {
      id: "a-event",
      label: "일정 만들기",
      hint: "/event 제목 12/24 10:00-11:00",
      tag: "명령",
      run: () => fill("/event "),
    },
    {
      id: "a-note",
      label: "기억 저장",
      hint: "/note 내용",
      tag: "명령",
      run: () => fill("/note "),
    },
    {
      id: "a-space",
      label: "새 스페이스",
      hint: "/space 이름",
      tag: "명령",
      run: () => fill("/space "),
    },
    {
      id: "n-today",
      label: "오늘로 가기",
      tag: "이동",
      run: () => go("/today"),
    },
    {
      id: "n-activity",
      label: "활동/프로세스",
      tag: "이동",
      run: () => go("/activity"),
    },
    {
      id: "n-approvals",
      label: "승인 대기",
      tag: "이동",
      run: () => go("/approvals"),
    },
    {
      id: "n-settings",
      label: "설정",
      tag: "이동",
      run: () => go("/settings"),
    },
    {
      id: "t-light",
      label: "라이트 테마",
      tag: "테마",
      run: () => theme("light"),
    },
    {
      id: "t-dark",
      label: "다크 테마",
      tag: "테마",
      run: () => theme("dark"),
    },
    {
      id: "t-system",
      label: "시스템 테마 따르기",
      tag: "테마",
      run: () => theme("system"),
    },
  ];
  const query = text.trim().toLowerCase();
  const hits: Item[] =
    !slash && query && settled === text.trim()
      ? (preview.data?.hits ?? []).map((hit) => ({
          id: `${hit.kind}-${hit.id}`,
          label: hit.title,
          hint: hit.subtitle ?? undefined,
          tag: HIT_TAG[hit.kind],
          run: () =>
            hit.kind === "space"
              ? go(spacePath(hit.id))
              : hit.kind === "bot"
                ? go(`/today?bot=${hit.id}`) // talk to that bot in #today
                : go(
                    spacePath(
                      hit.space_id,
                      hit.kind === "task"
                        ? "tasks"
                        : hit.kind === "event"
                          ? "events"
                          : "memories",
                    ),
                  ),
        }))
      : [];
  const items: Item[] = slash
    ? [
        {
          id: "slash",
          label:
            preview.data?.action && settled === text.trim()
              ? preview.data.action
              : "명령 실행",
          tag: "Enter",
          run: () => run(),
        },
      ]
    : [
        ...hits,
        ...actions.filter(
          (a) => !query || a.label.toLowerCase().includes(query),
        ),
        ...(query
          ? [
              {
                id: "ask",
                label: `Argos에게: ${text.trim()}`,
                hint:
                  spaceId && spaceId !== todayId
                    ? "이 스페이스 대화로 보내요"
                    : "#today 대화로 보내요",
                tag: "AI",
                run: () => run(),
              },
            ]
          : []),
      ];
  const current = Math.min(active, Math.max(0, items.length - 1));

  const onKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown") setActive((current + 1) % items.length);
    else if (event.key === "ArrowUp")
      setActive((current - 1 + items.length) % items.length);
    else if (event.key === "Enter") items[current]?.run();
    else if (event.key === "Escape") close();
    else return;
    event.preventDefault();
  };
  const error =
    runCommand.error ??
    (slash && settled === text.trim() ? preview.error : null);

  return (
    <div
      className={`fixed inset-0 z-50 flex items-start justify-center ${quick ? "p-2" : "px-4 pt-[12vh] max-md:pt-[calc(env(safe-area-inset-top)+16px)]"}`}
    >
      {!quick && (
        <button
          type="button"
          aria-label="명령 창 닫기"
          className="absolute inset-0 bg-black/30"
          onClick={close}
        />
      )}
      <div
        role="dialog"
        aria-label="명령"
        className={`${popover} relative flex max-h-[70vh] w-[620px] max-w-full flex-col overflow-hidden`}
      >
        <input
          ref={input}
          role="combobox"
          aria-expanded="true"
          aria-controls="command-list"
          aria-activedescendant={
            items[current] ? `cmd-${items[current].id}` : undefined
          }
          aria-label="검색하거나 명령하기"
          value={text}
          readOnly={busy}
          aria-busy={busy}
          onChange={(e) => {
            setText(e.target.value);
            setActive(0);
          }}
          onKeyDown={onKey}
          placeholder="검색하거나, /task 같은 명령, 또는 Argos에게 부탁하기"
          className="h-14 w-full border-0 border-b border-line-soft bg-transparent px-5 text-[15px] text-text outline-none placeholder:text-meta"
        />
        {error && (
          <div className="px-5 pt-3">
            <ErrorText error={error} />
          </div>
        )}
        <div
          id="command-list"
          role="listbox"
          aria-label="결과"
          className="flex min-h-0 flex-col gap-0.5 overflow-y-auto p-1.5"
        >
          {items.map((item, index) => (
            // The input keeps focus and handles the keys (aria-activedescendant).
            // biome-ignore lint/a11y/useKeyWithClickEvents: the combobox handles keys
            <div
              key={item.id}
              id={`cmd-${item.id}`}
              role="option"
              tabIndex={-1}
              aria-selected={index === current}
              aria-disabled={busy && (item.id === "slash" || item.id === "ask")}
              onMouseEnter={() => setActive(index)}
              onMouseDown={(e) => e.preventDefault()}
              onClick={item.run}
              className={`flex cursor-pointer items-center gap-3 rounded-xl px-3 py-2 ${
                index === current ? "bg-inset" : ""
              }`}
            >
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="truncate text-[13.5px] text-ink">
                  {item.label}
                </span>
                {item.hint && (
                  <span className="truncate text-[12px] text-meta">
                    {item.hint}
                  </span>
                )}
              </span>
              <Chip>{item.tag}</Chip>
            </div>
          ))}
        </div>
        <p className="m-0 flex gap-3 border-t border-line-soft px-5 py-2 text-[11.5px] text-meta">
          <span>↑↓ 고르기</span>
          <span>Enter 실행</span>
          <span>Esc 닫기</span>
          {busy && <span className="ml-auto">처리 중…</span>}
        </p>
      </div>
    </div>
  );
}
