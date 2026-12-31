import {
  type CSSProperties,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { flushSync } from "react-dom";
import { matchPath, useLocation } from "react-router";
import {
  ACTIVE,
  useCancelRun,
  useCloseBrowser,
  useInstallBrowser,
  useJobs,
  useRuns,
  useSpaces,
} from "./api";
import {
  type BrowserState,
  readBrowser,
  sendBrowser,
  setBrowserSpace,
  showBrowser,
  useBrowser,
  useLook,
} from "./browserStore";
import { t } from "./i18n";
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  ExternalIcon,
  GlobeIcon,
  LockIcon,
  PanelRightIcon,
  ReloadIcon,
} from "./icons";
import { confirmLink, openable } from "./links";
import { DownloadProgress } from "./pages/settings/JobProgress";
import { btn, card, ErrorText, field, SectionTitle } from "./ui";

/** The page's own width; its height (`state.height`) follows the panel, within these.
 * Clicks are sent in these pixels. */
const WIDTH = 1000;
const HEIGHT = [700, 1800] as const;
/** A resize has settled when nothing moved for this long. */
const SETTLED = 300;
const KEYS = new Set([
  "Enter",
  "Backspace",
  "Delete",
  "Tab",
  "Escape",
  "ArrowUp",
  "ArrowDown",
  "ArrowLeft",
  "ArrowRight",
]);

/** Asks for a page as tall as `area` has room for. With several windows open, the one in
 * use decides: only a focused window asks, also when it gets the focus back. It never asks
 * because the page got another height: a panel on another device is in use too, and the two
 * would change it in turn for ever. */
function usePageHeight(area: RefObject<HTMLElement | null>) {
  const [wanted, setWanted] = useState(0);
  const { connections } = useBrowser();
  useEffect(() => {
    const el = area.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const free = Math.round((WIDTH * el.clientHeight) / el.clientWidth);
        if (free) setWanted(Math.min(Math.max(free, HEIGHT[0]), HEIGHT[1]));
      }, SETTLED);
    });
    observer.observe(el);
    return () => {
      clearTimeout(timer);
      observer.disconnect();
    };
  }, [area]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: asks again on a new connection
  useEffect(() => {
    if (!wanted) return;
    const ask = () => sendBrowser({ type: "size", height: wanted });
    if (document.hasFocus()) ask();
    window.addEventListener("focus", ask);
    return () => window.removeEventListener("focus", ask);
  }, [wanted, connections]);
}

/** The agent's mouse: it glides from its last place to where the agent pressed, and a
 * ring marks the press once it is there. */
function AgentPointer({ small = false }: { small?: boolean }) {
  const { pointer, frame, state } = useBrowser();
  // Not on a picture of another size: something else is there.
  if (!pointer || !state || pointer.size !== frame?.size) return null;
  const at = {
    left: `${(pointer.x / WIDTH) * 100}%`,
    top: `${(pointer.y / state.height) * 100}%`,
  };
  return (
    <>
      <span
        key={pointer.n}
        aria-hidden="true"
        className={`browser-ping pointer-events-none absolute rounded-full border-2 border-cta opacity-0 ${small ? "size-3" : "size-6"}`}
        style={at}
      />
      {/* The arrow's tip is the drawing's top left corner. */}
      <svg
        aria-hidden="true"
        data-testid="agent-pointer"
        viewBox="0 0 16 22"
        className={`browser-pointer pointer-events-none absolute fill-ink stroke-card stroke-[1.5] ${small ? "w-2.5" : "w-4"}`}
        style={at}
      >
        <path strokeLinejoin="round" d="M1 1v16l4.4-4 3 7 3.2-1.4-3-6.8H15z" />
      </svg>
    </>
  );
}

function Screen({ controlled }: { controlled: boolean }) {
  const { frame, state } = useBrowser();
  const height = state?.height ?? HEIGHT[0];
  const typing = useRef<HTMLTextAreaElement>(null);
  const composing = useRef(false);
  const composed = useRef(""); // what the page shows of it
  const compose = (text: string) => {
    if (text !== composed.current) sendBrowser({ type: "compose", text });
    composed.current = text;
  };
  // Whatever the field holds (typed, pasted or a finished Hangul syllable) goes over.
  const flush = () => {
    const input = typing.current;
    if (!input?.value) return;
    sendBrowser({ type: "text", text: input.value });
    input.value = "";
  };
  const click = (event: MouseEvent<HTMLButtonElement>) => {
    if (!controlled || !frame) return;
    const box = event.currentTarget.getBoundingClientRect();
    const scale = WIDTH / box.width; // the picture's own, whatever the page's height is now
    sendBrowser({
      type: "click",
      x: (event.clientX - box.left) * scale,
      y: (event.clientY - box.top) * scale,
      size: frame.size,
    });
    typing.current?.focus();
  };
  const key = (event: KeyboardEvent) => {
    // 229: the input method took this key. Safari tells of it after `compositionend`: the
    // Backspace that emptied a syllable is not one for the page.
    if (
      composing.current ||
      event.nativeEvent.isComposing ||
      event.keyCode === 229
    )
      return;
    // Tab goes to the page, so another key has to lead out of it.
    if (event.key === "F6") document.getElementById("browser-control")?.focus();
    const shortcut = (event.metaKey || event.ctrlKey) && event.key === "a";
    if (!KEYS.has(event.key) && !shortcut) return;
    event.preventDefault();
    sendBrowser({ type: "key", key: shortcut ? "ControlOrMeta+a" : event.key });
  };
  return (
    <div
      className="relative w-full shrink-0 overflow-hidden bg-card"
      style={{ aspectRatio: `${WIDTH} / ${height}` }}
      onWheel={(event) => {
        if (controlled && frame)
          sendBrowser({ type: "scroll", dy: event.deltaY, size: frame.size });
      }}
    >
      <button
        type="button"
        aria-label={t("브라우저 화면", "Browser screen")}
        className={`block size-full border-0 bg-transparent p-0 ${controlled ? "cursor-pointer" : "cursor-default"}`}
        onClick={click}
      >
        {frame && (
          <img
            alt=""
            draggable={false}
            className="block w-full" // its own height: a frame from before a resize is not stretched
            src={`data:image/jpeg;base64,${frame.data}`}
          />
        )}
      </button>
      {!controlled && <AgentPointer />}
      <textarea
        ref={typing}
        aria-label={t(
          "브라우저에 입력 (F6을 누르면 나가요)",
          "Type in the browser (press F6 to leave)",
        )}
        tabIndex={controlled ? 0 : -1}
        className="absolute bottom-0 left-0 h-px w-px resize-none border-0 p-0 opacity-0"
        onKeyDown={key}
        onCompositionStart={() => {
          composing.current = true;
        }}
        onCompositionEnd={() => {
          composing.current = false;
          if (!typing.current?.value) compose(""); // given up
          composed.current = "";
          flush();
        }}
        onInput={(event) => {
          if (!composing.current) flush();
          // Safari empties the field for a moment before it puts the finished text there.
          else if (
            (event.nativeEvent as InputEvent).inputType !==
            "deleteCompositionText"
          )
            compose(event.currentTarget.value);
        }}
      />
    </div>
  );
}

/** What the user does in the toolbar: it takes the browser first, like 내가 하기. */
function steer(state: BrowserState, message: Record<string, unknown>) {
  if (!state.controlled) sendBrowser({ type: "control", on: true });
  sendBrowser(message);
}

/** The address as browsers show it: whether it is safe, the host clear, the rest dim.
 * Pressing it gives the whole address to edit. */
function Address({ state }: { state: BrowserState }) {
  const [editing, setEditing] = useState<string>();
  const input = useRef<HTMLInputElement>(null);
  const url = URL.canParse(state.url) ? new URL(state.url) : undefined;
  const web = url && /^https?:$/.test(url.protocol) ? url : undefined;
  return (
    <form
      className="relative min-w-0 flex-1"
      onSubmit={(event) => {
        event.preventDefault();
        const to = editing?.trim();
        if (to) steer(state, { type: "goto", url: to });
        input.current?.blur();
      }}
    >
      <input
        ref={input}
        aria-label={t("주소", "Address")}
        spellCheck={false}
        autoCapitalize="off"
        className={`h-8 w-full rounded-full border border-transparent bg-inset px-3 text-[12.5px] outline-none focus:border-step-3 ${editing === undefined ? "text-transparent" : "text-text"}`}
        value={editing ?? state.url}
        onFocus={(event) => {
          const field = event.currentTarget;
          setEditing(state.url);
          setTimeout(() => field.select());
        }}
        onBlur={() => setEditing(undefined)}
        onChange={(event) => setEditing(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape") event.currentTarget.blur();
        }}
      />
      {editing === undefined && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 flex items-center gap-1.5 px-3 text-[12.5px] text-meta"
        >
          {web?.protocol === "https:" && (
            <span className="shrink-0">
              <LockIcon />
            </span>
          )}
          {web?.protocol === "http:" && (
            <span className="shrink-0 text-warn">
              {t("안전하지 않음", "Not secure")}
            </span>
          )}
          <span className="truncate">
            {web ? (
              <>
                <span className="text-ink">{web.host}</span>
                {(web.pathname + web.search + web.hash).replace(/^\/$/, "")}
              </>
            ) : (
              state.url
            )}
          </span>
        </span>
      )}
    </form>
  );
}

/** Opens or folds the panel. With the keyboard (`keys`) the focus goes to its fold button,
 * and back to the switch that is on screen. */
export function toggleBrowser(shown: boolean, keys: boolean) {
  const { state } = readBrowser();
  if (!state) return;
  // A page only the user opened is theirs no longer than they see it: folded away, an agent
  // may be asked about it.
  if (!shown && state.controlled && !state.run_id)
    sendBrowser({ type: "control", on: false });
  flushSync(() => showBrowser(shown));
  if (!keys) return;
  // The switch stands in the sidebar, beside the folded one and in the phone's top bar: only
  // the one on screen takes the focus.
  for (const button of document.querySelectorAll<HTMLElement>(
    shown ? "[data-folds-browser]" : "[data-opens-browser]",
  )) {
    if (button.closest("[inert]")) continue;
    button.focus();
    if (document.activeElement === button) return;
  }
}

const mac = /Mac/.test(navigator.platform);
const SHORTCUT = mac ? "⌥⌘\\" : "Ctrl+Alt+\\";

/** ⌥⌘\ (Ctrl+Alt+\), beside the sidebar's ⌘\. By the key's place: with ⌥ it writes
 * something else. */
export function useBrowserShortcut() {
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (
        event.code !== "Backslash" ||
        !event.altKey ||
        event.shiftKey ||
        !(event.metaKey || event.ctrlKey)
      )
        return;
      event.preventDefault();
      toggleBrowser(!readBrowser().shown, true);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}

/** A switch for the panel, wherever it stands: `children` when it has more than its icon. A
 * dot says that a page is open. */
export function BrowserSwitch({
  className,
  children,
}: {
  className: (shown: boolean) => string;
  children?: ReactNode;
}) {
  const { state, shown } = useBrowser();
  return (
    <button
      type="button"
      data-opens-browser
      aria-label={t("브라우저", "Browser")}
      aria-expanded={shown}
      title={t(
        `브라우저 ${shown ? "접기" : "열기"} (${SHORTCUT})${state?.open ? " · 열린 페이지가 있어요" : ""}`,
        `${shown ? "Hide" : "Show"} browser (${SHORTCUT})${state?.open ? " · A page is open" : ""}`,
      )}
      disabled={!state}
      className={`relative disabled:opacity-35 ${className(shown)}`}
      onClick={(event) => toggleBrowser(!shown, event.detail === 0)}
    >
      <GlobeIcon />
      {children}
      {state?.open && (
        <span
          aria-hidden="true"
          className={`size-2 shrink-0 rounded-full bg-cta ${children ? "" : "absolute top-1 right-1"}`}
        />
      )}
    </button>
  );
}

function Toolbar({ state }: { state: BrowserState }) {
  const button = (
    name: string,
    icon: ReactNode,
    onClick: () => void,
    disabled = false,
  ) => (
    <button
      type="button"
      aria-label={name}
      title={name}
      disabled={disabled}
      className={`${btn.icon} disabled:opacity-35`}
      onClick={onClick}
    >
      {icon}
    </button>
  );
  return (
    <div
      role="toolbar"
      aria-label={t("브라우저 도구", "Browser toolbar")}
      className="flex h-[52px] shrink-0 items-center gap-0.5 px-2 pt-2" // level with the sidebar's top row
    >
      {state.open ? (
        <>
          {button(
            t("뒤로", "Back"),
            <ArrowLeftIcon />,
            () => steer(state, { type: "back" }),
            !state.can_back,
          )}
          {button(
            t("앞으로", "Forward"),
            <ArrowRightIcon />,
            () => steer(state, { type: "forward" }),
            !state.can_forward,
          )}
          {button(t("새로고침", "Reload"), <ReloadIcon />, () =>
            steer(state, { type: "reload" }),
          )}
          <div className="flex min-w-0 flex-1 px-1">
            <Address state={state} />
          </div>
          {button(
            t("내 브라우저에서 열기", "Open in your browser"),
            <ExternalIcon />,
            () => confirmLink(state.url),
            !openable(state.url),
          )}
        </>
      ) : (
        <h2 className="m-0 min-w-0 flex-1 truncate px-2 text-[13.5px] font-medium text-ink">
          {t("에이전트 브라우저", "Agent browser")}
        </h2>
      )}
      <button
        type="button"
        data-folds-browser
        aria-label={t("브라우저 접기", "Hide browser")}
        aria-expanded="true"
        title={t(`브라우저 접기 (${SHORTCUT})`, `Hide browser (${SHORTCUT})`)}
        className={btn.icon}
        onClick={(event) => toggleBrowser(false, event.detail === 0)}
      >
        <PanelRightIcon />
      </button>
    </div>
  );
}

/** The browser itself comes once, on request. */
function InstallBrowser({ state }: { state: BrowserState }) {
  const install = useInstallBrowser();
  const { data: jobs = [] } = useJobs();
  if (state.installing)
    return (
      <div className="flex w-full max-w-[420px] flex-wrap items-center gap-2">
        <DownloadProgress
          job={jobs.find((j) => j.ref === "browser" && j.status === "running")}
        />
      </div>
    );
  return (
    <>
      <button
        type="button"
        className={btn.cta}
        disabled={install.isPending}
        onClick={() => install.mutate(undefined)}
      >
        {t("브라우저 내려받기 (약 200MB)", "Download browser (about 200 MB)")}
      </button>
      <ErrorText error={install.error} />
    </>
  );
}

/** No page is open: what this is, and a way to open one. */
function StartPage({ state }: { state: BrowserState }) {
  const [address, setAddress] = useState("");
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-8 pb-24 text-center">
      <p className="m-0 max-w-[340px] text-[13.5px] text-balance break-keep text-text-2">
        {t(
          "에이전트가 웹을 열면 여기에 보여요. 주소를 적어 직접 열 수도 있어요. 내 로그인 정보가 없는 빈 브라우저예요.",
          "When an agent opens a website, you see it here. You can also type an address to open one yourself. This is a clean browser without any of your logins.",
        )}
      </p>
      {state.installed ? (
        <form
          className="flex w-full max-w-[340px] items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            const url = address.trim();
            if (url) steer(state, { type: "goto", url });
          }}
        >
          <input
            aria-label={t("주소", "Address")}
            className={field}
            placeholder="example.com"
            spellCheck={false}
            autoCapitalize="off"
            value={address}
            onChange={(event) => setAddress(event.target.value)}
          />
          <button type="submit" className={btn.cta} disabled={!address.trim()}>
            {t("열기", "Open")}
          </button>
        </form>
      ) : (
        <InstallBrowser state={state} />
      )}
    </div>
  );
}

const WIDTH_KEY = "argos.browserWidth";
const NARROWEST = 360;

function savedWidth(): number | undefined {
  try {
    return Number(localStorage.getItem(WIDTH_KEY)) || undefined;
  } catch {
    return undefined;
  }
}

/** The panel's left edge: drag it, or move it with ← →. A double click resets it. */
function Edge({
  onWidth,
  onDrag,
}: {
  onWidth: (width?: number) => void;
  onDrag: (dragging: boolean) => void;
}) {
  const [now, setNow] = useState(0);
  const panel = (el: Element) => el.closest("aside")?.offsetWidth ?? 0;
  const save = (width?: number) => {
    const next = width && Math.max(NARROWEST, Math.round(width));
    onWidth(next);
    try {
      if (next) localStorage.setItem(WIDTH_KEY, String(next));
      else localStorage.removeItem(WIDTH_KEY);
    } catch {
      // storage is off: the width lasts until the page reloads
    }
  };
  return (
    // biome-ignore lint/a11y/useSemanticElements: an <hr> takes no focus and no drag
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={t("브라우저 패널 너비", "Browser panel width")}
      aria-valuenow={now}
      aria-valuemin={NARROWEST}
      tabIndex={0}
      title={t(
        "끌어서 너비 바꾸기, 두 번 눌러 되돌리기",
        "Drag to resize, double-click to reset",
      )}
      className="absolute inset-y-0 left-0 z-10 w-2 cursor-col-resize touch-none outline-none after:absolute after:inset-y-0 after:left-0 after:w-0.5 hover:after:bg-step-2 focus-visible:after:bg-ink active:after:bg-step-3 max-md:hidden"
      onFocus={(event) => setNow(panel(event.currentTarget))}
      onPointerDown={(event) =>
        event.currentTarget.setPointerCapture(event.pointerId)
      }
      onGotPointerCapture={() => onDrag(true)}
      onLostPointerCapture={() => onDrag(false)}
      onPointerMove={(event) => {
        if (event.currentTarget.hasPointerCapture(event.pointerId))
          save(window.innerWidth - event.clientX);
      }}
      onDoubleClick={() => save()}
      onKeyDown={(event) => {
        const step = { ArrowLeft: 24, ArrowRight: -24 }[event.key];
        if (!step) return;
        event.preventDefault();
        const width = panel(event.currentTarget) + step;
        save(width);
        setNow(width);
      }}
    />
  );
}

const FOLD_MS = 200;

/** The agent's browser beside the page: watch it, take over, hand it back, stop it, or use
 * it without an agent. Folds like the sidebar: the width moves, what is inside keeps its own. */
export function BrowserPanel() {
  const { state, shown } = useBrowser();
  const [width, setWidth] = useState(savedWidth);
  const [dragging, setDragging] = useState(false);
  // What is inside stays until it has slid away.
  const [inside, setInside] = useState(shown);
  useEffect(() => {
    if (shown) return setInside(true);
    const timer = setTimeout(() => setInside(false), FOLD_MS);
    return () => clearTimeout(timer);
  }, [shown]);
  const { pathname } = useLocation();
  const { data: spaces = [] } = useSpaces();
  const today = spaces.find((s) => s.kind === "system")?.id;
  const space =
    matchPath("/s/:id/*", pathname)?.params.id ??
    (pathname.startsWith("/today") ? today : undefined);
  useEffect(() => setBrowserSpace(space), [space]);
  return (
    <div
      style={
        {
          // Dragged or not, the page beside it keeps some room.
          "--panel": width
            ? `clamp(${NARROWEST}px, ${width}px, max(${NARROWEST}px, 100vw - 600px))`
            : `clamp(${NARROWEST}px, 42vw, 760px)`,
        } as CSSProperties
      }
      className={`relative min-h-0 overflow-x-clip ease-out motion-reduce:transition-none max-md:fixed max-md:inset-0 max-md:z-30 max-md:w-full ${dragging ? "" : "transition-[width,visibility] duration-200"} ${shown ? "w-(--panel)" : "w-0 max-md:invisible"}`}
    >
      {state && (shown || inside) && (
        <aside
          aria-label={t("에이전트 브라우저", "Agent browser")}
          aria-hidden={!shown}
          inert={!shown}
          className={`to-window-top relative h-full w-(--panel) border-l border-line-soft bg-sidebar transition-[translate,opacity] duration-200 ease-out before:-left-px before:border-l motion-reduce:transition-none max-md:w-full ${shown ? "translate-x-0 opacity-100 starting:translate-x-6 starting:opacity-0" : "translate-x-6 opacity-0"}`}
        >
          <Edge onWidth={setWidth} onDrag={setDragging} />
          <Panel state={state} />
        </aside>
      )}
    </div>
  );
}

function Panel({ state }: { state: BrowserState }) {
  const area = useRef<HTMLDivElement>(null);
  usePageHeight(area);
  useLook("panel");
  const { controlled } = state;
  return (
    <div className="flex h-full flex-col max-md:pt-[env(safe-area-inset-top)] max-md:pb-[env(safe-area-inset-bottom)]">
      <Toolbar state={state} />
      <div className="relative shrink-0 overflow-hidden border-b border-line-soft">
        {state.open && (
          <h2
            className="m-0 h-7 truncate px-4 text-[12.5px] font-medium text-text-2"
            title={state.title}
          >
            {state.title ||
              (state.loading
                ? t("여는 중…", "Opening…")
                : t("제목 없는 페이지", "Untitled page"))}
          </h2>
        )}
        {state.loading && (
          <span
            role="progressbar"
            aria-label={t("페이지 여는 중", "Opening page")}
            className="browser-load absolute bottom-0 left-0 h-0.5 w-full bg-cta"
          />
        )}
      </div>
      <div
        className={`relative flex min-h-0 flex-1 flex-col ${controlled && state.open ? "after:pointer-events-none after:absolute after:inset-0 after:border-[3px] after:border-cta" : ""}`}
      >
        <div
          ref={area}
          className="flex min-h-0 flex-1 flex-col overflow-y-auto"
        >
          {state.open ? (
            <Screen controlled={controlled} />
          ) : (
            <StartPage state={state} />
          )}
        </div>
        {(state.open || controlled) && <Strip state={state} />}
      </div>
    </div>
  );
}

/** Joined to the page: what happens in it now, and whose hands it is in. */
function Strip({ state }: { state: BrowserState }) {
  const cancel = useCancelRun();
  const close = useCloseBrowser();
  const { data: runs = [] } = useRuns(undefined, false);
  const { controlled } = state;
  const working =
    !!state.action ||
    runs.some((r) => r.id === state.run_id && ACTIVE.has(r.status));
  const doing = controlled
    ? t("내가 조작하는 중", "You're in control")
    : state.action ||
      (working
        ? t("다음 할 일을 정하는 중", "Choosing next step")
        : t("쉬는 중", "Idle"));
  return (
    <div
      className={`shrink-0 border-t ${controlled ? "border-cta bg-cta/20" : "border-line-soft bg-sidebar"}`}
    >
      {(state.problem || close.error) && (
        <p role="alert" className="m-0 px-4 pt-2 text-[12.5px] text-danger">
          {state.problem || <ErrorText error={close.error} />}
        </p>
      )}
      <div className="flex items-center gap-2 py-2 pr-3 pl-4">
        <span
          aria-hidden="true"
          className={`size-2 shrink-0 rounded-full ${controlled || working ? "bg-cta" : "bg-line"} ${working && !controlled ? "motion-safe:animate-pulse" : ""}`}
        />
        <p
          role="status"
          title={doing}
          className={`m-0 min-w-0 flex-1 truncate text-[13px] ${controlled ? "font-medium text-ink" : "text-text-2"}`}
        >
          {doing}
        </p>
        <button
          id="browser-control"
          type="button"
          className={controlled ? btn.cta : btn.outline}
          onClick={() => sendBrowser({ type: "control", on: !controlled })}
        >
          {controlled
            ? t("이어서 해", "Hand back")
            : t("내가 하기", "Take over")}
        </button>
        {state.open && (
          <button
            type="button"
            className={working ? btn.danger : btn.outline}
            onClick={() => {
              if (state.run_id && working) cancel.mutate(state.run_id);
              close.mutate(undefined);
            }}
          >
            {working
              ? t("중지하고 닫기", "Stop and close")
              : t("페이지 닫기", "Close page")}
          </button>
        )}
      </div>
    </div>
  );
}

/** In the conversation that is browsing: a small laptop that opens, its screen live.
 * Pressing it opens the panel. */
export function useBrowserMini(spaceId: string) {
  const { state, shown } = useBrowser();
  return !!state?.open && state.space_id === spaceId && !shown;
}

/** What the text gives up for the laptop at its right: 20px between, and its width. */
const LAPTOP = 20 + 220;
/** The narrowest the text beside it may get. */
const TEXT = 360;
/** For all that scrolls past the laptop. */
export const pastLaptop = "pr-(--laptop,0px)";

/** Whether the laptop has room beside the conversation (`content`), and `--laptop`: the
 * width the text gives up for it. */
export function useLaptopRoom(
  on: boolean,
  content: RefObject<HTMLElement | null>,
) {
  const [aside, setAside] = useState(false);
  // Before the first paint with the laptop, so the text moves once.
  useLayoutEffect(() => {
    const box = content.current;
    if (!on || !box || typeof ResizeObserver === "undefined") return;
    const root = document.documentElement;
    const measure = () => {
      const fits = box.clientWidth >= TEXT + LAPTOP;
      root.style.setProperty("--laptop", fits ? `${LAPTOP}px` : "0px");
      setAside(fits);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--laptop");
    };
  }, [on, content]);
  return aside;
}

/** Stands a little above the composer's box, its side in line with it. `aside`: at its right
 * end, beside the text, else at its left. */
export function BrowserMini({
  spaceId,
  aside,
}: {
  spaceId: string;
  aside: boolean;
}) {
  const { state, frame, pointer } = useBrowser();
  const on = useBrowserMini(spaceId);
  useLook("laptop", on);
  if (!on || !state) return null;
  // The lid keeps a laptop's shape: of a taller page, the part around the last press.
  const above = Math.min(
    Math.max((pointer?.y ?? 0) - HEIGHT[0] / 2, 0),
    state.height - HEIGHT[0],
  );
  return (
    <button
      type="button"
      aria-label={t("에이전트 브라우저 크게 보기", "Enlarge the agent browser")}
      className={`laptop group absolute bottom-[calc(100%+12px)] flex cursor-pointer flex-col items-center border-0 bg-transparent p-0 text-left ${
        aside ? "-right-px w-[220px]" : "-left-px w-[min(220px,55%)]"
      }`}
      onClick={() => showBrowser(true)}
    >
      <span className="laptop-lid block w-[88%] rounded-t-xl bg-ink px-[5px] pt-[5px] transition-transform duration-150 group-hover:scale-[1.03] motion-reduce:transition-none">
        <span
          className="relative block overflow-hidden rounded-t-[7px] bg-card"
          style={{ aspectRatio: `${WIDTH} / ${HEIGHT[0]}` }}
        >
          <span
            className="absolute inset-x-0 top-0 block transition-[translate] duration-300 motion-reduce:transition-none"
            style={{
              aspectRatio: `${WIDTH} / ${state.height}`,
              translate: `0 ${(-above / state.height) * 100}%`,
            }}
          >
            {frame && (
              <img
                alt=""
                draggable={false}
                className="laptop-screen block w-full"
                src={`data:image/jpeg;base64,${frame.data}`}
              />
            )}
            {!state.controlled && <AgentPointer small />}
          </span>
        </span>
        {/* On the lid's own edge, so it covers nothing of the conversation. */}
        <span className="block truncate px-1 text-center text-[11px] leading-5 text-on-dark">
          {state.controlled
            ? t("직접 조작 중", "You're in control")
            : state.action ||
              state.title ||
              t("브라우저 열림", "Browser open")}{" "}
          {t("· 눌러서 크게 보기", "· Click to enlarge")}
        </span>
      </span>
      <span
        aria-hidden="true"
        className="relative block h-2.5 w-full rounded-t-sm bg-step-3 after:absolute after:top-0 after:left-1/2 after:h-1 after:w-14 after:-translate-x-1/2 after:rounded-b-md after:bg-line"
      />
    </button>
  );
}

/** Settings: the one-time download and a way to open the browser yourself. */
export function BrowserSection() {
  const { state } = useBrowser();
  if (!state) return null;
  return (
    <section
      className={`${card} flex flex-col items-start gap-3 p-5`}
      aria-labelledby="browser"
    >
      <SectionTitle
        id="browser"
        title={t("에이전트 브라우저", "Agent browser")}
        hint={t(
          "에이전트가 웹을 열어 작업하고, 그 화면을 앱에서 볼 수 있어요. 내 로그인 정보가 없는 빈 브라우저예요. 처음 한 번 약 200MB를 내려받아요.",
          "Agents browse the web in it, and you can watch in the app. It's a clean browser without any of your logins. It downloads about 200 MB the first time.",
        )}
      />
      {state.installed ? (
        <button
          type="button"
          className={btn.outline}
          onClick={() => showBrowser(true)}
        >
          {t("브라우저 패널 열기", "Open browser panel")}
        </button>
      ) : (
        <InstallBrowser state={state} />
      )}
    </section>
  );
}
