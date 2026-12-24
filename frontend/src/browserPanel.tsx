import {
  type KeyboardEvent,
  type MouseEvent,
  type RefObject,
  useEffect,
  useRef,
  useState,
} from "react";
import { useCancelRun, useCloseBrowser, useInstallBrowser } from "./api";
import {
  type BrowserState,
  sendBrowser,
  showBrowser,
  useBrowser,
} from "./browserStore";
import { btn, card, ErrorText, field, label } from "./ui";

/** The page's own width; its height (`state.height`) follows the panel, within these.
 * Clicks are sent in these pixels. */
const WIDTH = 1000;
const HEIGHT = [700, 1600] as const;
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
 * use decides: only a focused window asks, also when it gets the focus back. */
function usePageHeight(area: RefObject<HTMLElement | null>, height = 0) {
  const [wanted, setWanted] = useState(0);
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
  useEffect(() => {
    if (!wanted || wanted === height) return;
    const ask = () => sendBrowser({ type: "size", height: wanted });
    if (document.hasFocus()) ask();
    window.addEventListener("focus", ask);
    return () => window.removeEventListener("focus", ask);
  }, [wanted, height]);
}

/** The agent's mouse: it glides from its last place to where the agent pressed, and a
 * ring marks the press once it is there. */
function AgentPointer({ small = false }: { small?: boolean }) {
  const { pointer, state } = useBrowser();
  if (!pointer || !state) return null;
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
  // Whatever the field holds (typed, pasted or a finished Hangul syllable) goes over.
  const flush = () => {
    const input = typing.current;
    if (!input?.value) return;
    sendBrowser({ type: "text", text: input.value });
    input.value = "";
  };
  const click = (event: MouseEvent<HTMLButtonElement>) => {
    if (!controlled) return;
    const box = event.currentTarget.getBoundingClientRect();
    sendBrowser({
      type: "click",
      x: ((event.clientX - box.left) / box.width) * WIDTH,
      y: ((event.clientY - box.top) / box.height) * height,
    });
    typing.current?.focus();
  };
  const key = (event: KeyboardEvent) => {
    if (composing.current || event.nativeEvent.isComposing) return;
    const shortcut = (event.metaKey || event.ctrlKey) && event.key === "a";
    if (!KEYS.has(event.key) && !shortcut) return;
    event.preventDefault();
    sendBrowser({ type: "key", key: shortcut ? "ControlOrMeta+a" : event.key });
  };
  return (
    <div
      className={`relative w-full shrink-0 overflow-hidden rounded-xl border bg-card ${controlled ? "border-cta" : "border-line"}`}
      style={{ aspectRatio: `${WIDTH} / ${height}` }}
      onWheel={(event) => {
        if (controlled) sendBrowser({ type: "scroll", dy: event.deltaY });
      }}
    >
      <button
        type="button"
        aria-label="브라우저 화면"
        className={`block size-full border-0 bg-transparent p-0 ${controlled ? "cursor-pointer" : "cursor-default"}`}
        onClick={click}
      >
        {frame && (
          <img
            alt=""
            draggable={false}
            className="block w-full" // its own height: a frame from before a resize is not stretched
            src={`data:image/jpeg;base64,${frame}`}
          />
        )}
      </button>
      {!controlled && <AgentPointer />}
      <textarea
        ref={typing}
        aria-label="브라우저에 입력"
        tabIndex={controlled ? 0 : -1}
        className="absolute bottom-0 left-0 h-px w-px resize-none border-0 p-0 opacity-0"
        onKeyDown={key}
        onCompositionStart={() => {
          composing.current = true;
        }}
        onCompositionEnd={() => {
          composing.current = false;
          flush();
        }}
        onInput={() => {
          if (!composing.current) flush();
        }}
      />
    </div>
  );
}

/** The agent's browser beside the page: watch it, take over, hand it back, stop it. */
export function BrowserPanel() {
  const { state, shown } = useBrowser();
  if (!state || !shown) return null;
  return <Panel state={state} />;
}

function Panel({ state }: { state: BrowserState }) {
  const cancel = useCancelRun();
  const close = useCloseBrowser();
  const [address, setAddress] = useState("");
  const area = useRef<HTMLDivElement>(null);
  usePageHeight(area, state.height);
  const { controlled } = state;
  return (
    <aside
      aria-label="에이전트 브라우저"
      className="panel-in to-window-top relative min-h-0 w-[clamp(360px,42vw,760px)] border-l border-line-soft bg-sidebar before:-left-px before:border-l max-md:fixed max-md:inset-0 max-md:z-30 max-md:w-full"
    >
      <div className="flex h-full flex-col gap-3 overflow-y-auto p-4 max-md:pt-[calc(16px+env(safe-area-inset-top))]">
        <div className="flex items-center gap-2">
          <span
            aria-hidden="true"
            className={`size-2 rounded-full ${state.action ? "bg-cta motion-safe:animate-pulse" : "bg-line"}`}
          />
          <h2 className="m-0 text-[14px] font-medium text-ink">
            에이전트 브라우저
          </h2>
          <button
            type="button"
            className={`${btn.ghost} ml-auto`}
            onClick={() => showBrowser(false)}
          >
            접기
          </button>
        </div>
        {controlled ? (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (address.trim()) {
                sendBrowser({ type: "goto", url: address.trim() });
                setAddress("");
              }
            }}
          >
            <input
              className={field}
              aria-label="주소"
              placeholder={state.url || "주소를 적고 Enter"}
              value={address}
              onChange={(e) => setAddress(e.target.value)}
            />
          </form>
        ) : (
          <p className="m-0 truncate text-[12.5px] text-meta" title={state.url}>
            {state.url || "열린 페이지가 없어요"}
          </p>
        )}
        <div ref={area} className="min-h-0 flex-1 overflow-y-auto">
          <Screen controlled={controlled} />
        </div>
        <p role="status" className="m-0 min-h-5 text-[13px] text-text-2">
          {controlled
            ? "직접 조작 중이에요. 에이전트는 기다려요."
            : state.action}
        </p>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={controlled ? btn.cta : btn.outline}
            onClick={() => sendBrowser({ type: "control", on: !controlled })}
          >
            {controlled ? "이어서 해" : "내가 하기"}
          </button>
          {state.open && (
            <button
              type="button"
              className={btn.danger}
              onClick={() => {
                if (state.run_id && state.action) cancel.mutate(state.run_id);
                close.mutate(undefined);
              }}
            >
              중지하고 닫기
            </button>
          )}
        </div>
        {close.error && <ErrorText error={close.error} />}
      </div>
    </aside>
  );
}

/** In the conversation that is browsing: a small laptop that opens, its screen live.
 * Pressing it opens the panel. */
export function useBrowserMini(spaceId: string) {
  const { state, shown } = useBrowser();
  return !!state?.open && state.space_id === spaceId && !shown;
}

export function BrowserMini({ spaceId }: { spaceId: string }) {
  const { state, frame, pointer } = useBrowser();
  if (!useBrowserMini(spaceId) || !state) return null;
  // The lid keeps a laptop's shape: of a taller page, the part around the last press.
  const above = Math.min(
    Math.max((pointer?.y ?? 0) - HEIGHT[0] / 2, 0),
    state.height - HEIGHT[0],
  );
  return (
    <button
      type="button"
      aria-label="에이전트 브라우저 크게 보기"
      className="laptop group absolute bottom-full left-2 flex w-[min(220px,55%)] cursor-pointer flex-col items-center border-0 bg-transparent p-0 text-left"
      onClick={() => showBrowser(true)}
    >
      <span
        className="laptop-lid relative block w-[88%] overflow-hidden rounded-t-xl border-[5px] border-b-[7px] border-ink bg-card transition-transform duration-150 group-hover:scale-[1.03] motion-reduce:transition-none"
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
              src={`data:image/jpeg;base64,${frame}`}
            />
          )}
          {!state.controlled && <AgentPointer small />}
        </span>
      </span>
      <span
        aria-hidden="true"
        className="relative block h-2.5 w-full rounded-b-xl rounded-t-sm bg-step-3 after:absolute after:top-0 after:left-1/2 after:h-1 after:w-14 after:-translate-x-1/2 after:rounded-b-md after:bg-line"
      />
      <span className="mt-1 w-full truncate rounded-md bg-page text-center text-[12px] text-meta">
        {state.controlled
          ? "직접 조작 중"
          : state.action || state.title || "브라우저 열림"}{" "}
        · 눌러서 크게 보기
      </span>
    </button>
  );
}

/** Settings: the one-time download and a way to open the browser yourself. */
export function BrowserSection() {
  const { state } = useBrowser();
  const install = useInstallBrowser();
  if (!state) return null;
  return (
    <section className={`${card} flex flex-col items-start gap-2 p-5`}>
      <span className={label}>에이전트 브라우저</span>
      <p className="m-0 break-keep text-[13.5px] text-text-2">
        에이전트가 웹을 열어 작업하고, 그 화면을 앱에서 볼 수 있어요. 내 로그인
        정보가 없는 빈 브라우저예요. 처음 한 번 약 200MB를 내려받아요.
      </p>
      {state.installed ? (
        <button
          type="button"
          className={btn.outline}
          onClick={() => showBrowser(true)}
        >
          브라우저 패널 열기
        </button>
      ) : (
        <button
          type="button"
          className={btn.cta}
          disabled={state.installing || install.isPending}
          onClick={() => install.mutate(undefined)}
        >
          {state.installing ? "내려받는 중… (활동에서 진행 확인)" : "내려받기"}
        </button>
      )}
      {install.error && <ErrorText error={install.error} />}
    </section>
  );
}
