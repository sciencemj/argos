import { useEffect, useRef, useState } from "react";
import {
  useArtifactState,
  useCreateTask,
  useSaveArtifactState,
  useSendMessage,
} from "./api";
import { hostScript, WORKER_SHIM, workerApp } from "./artifactRuntime";
import { locale, t } from "./i18n";
import { ConfirmDialog } from "./ui";

/** Artifacts an agent drew with render_artifact. Everything renders inside an
 * <iframe sandbox> WITHOUT allow-same-origin, so nothing in it can reach Argos (its
 * cookies, API or DOM), plus a CSP with no network at all:
 * - html / svg / mermaid: sandbox="" (no scripts, so nothing can navigate or run);
 *   mermaid is rendered to SVG here first with securityLevel "strict".
 * - tsx: the only kind that runs code, and never in a document: see artifactRuntime.ts.
 *   The app gets `argos` (`state`, `theme`, `save(state)`, `action(name, payload)`,
 *   `onState(fn)`); our host script relays saves and actions over a MessageChannel to the
 *   parent, which saves state through the API and runs only allowlisted actions, each
 *   after the user confirms. */

export type ArtifactKind = "html" | "svg" | "mermaid" | "tsx";

// No network, no plugins or nested frames, no <base> or form targets.
const CSP_LOCKED =
  "base-uri 'none'; form-action 'none'; object-src 'none'; media-src 'none'; " +
  "frame-src 'none'; connect-src 'none'";
export const CSP_SCRIPTS =
  "default-src 'none'; script-src 'unsafe-inline'; worker-src blob:; " +
  `style-src 'unsafe-inline'; img-src data: blob:; font-src data:; ${CSP_LOCKED}`;
export const CSP_STATIC = `default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; ${CSP_LOCKED}`;
const MAX_STATE = 64_000; // the server's cap (tools.MAX_ARTIFACT_STATE)
const THEME_TOKENS = [
  "page",
  "card",
  "inset",
  "line",
  "line-soft",
  "ink",
  "text",
  "text-2",
  "meta",
  "cta",
  "on-cta",
  "danger",
] as const;

// The frame reports its height (no token needed: a clamped number is all it can say).
const HEIGHT_SCRIPT = `<script>(function(){var last=0;function post(){var h=Math.ceil(document.body.getBoundingClientRect().height);if(h!==last){last=h;parent.postMessage({argosArtifactHeight:h},"*")}}new ResizeObserver(post).observe(document.body);addEventListener("load",post);post()})()</script>`;

// Static pages run no script, but a link, a form or <meta http-equiv=refresh> still
// navigates, and <link> or a frame can still reach the network: those tags become inert
// x- elements. The HTML tokenizer only knows a tag by these literal letters.
export const defuse = (code: string) =>
  code.replace(
    /<(\/?)(a|area|link|meta|iframe|frame|frameset|object|embed|base|portal|fencedframe|form)\b/gi,
    "<$1x-$2",
  );

type Theme = { dark: boolean; tokens: Record<string, string> };

function readTheme(): Theme {
  const root = document.documentElement;
  const style = getComputedStyle(root);
  const tokens: Record<string, string> = {};
  for (const name of THEME_TOKENS) {
    const value = style.getPropertyValue(`--${name}`).trim();
    if (value) tokens[name] = value;
  }
  return { dark: root.dataset.theme === "dark", tokens };
}

function page(csp: string, body: string, theme: Theme, head = ""): string {
  const vars = Object.entries(theme.tokens)
    .map(([k, v]) => `--${k}:${v.replace(/[;{}<>]/g, "")}`)
    .join(";");
  const [bg, fg] = theme.dark ? ["#1c1b22", "#e8e6ee"] : ["#fff", "#1f1d24"];
  return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${csp}"><style>:root{${vars}}html,body{margin:0;padding:12px;color-scheme:${theme.dark ? "dark" : "light"};background:var(--card,${bg});color:var(--text,${fg});font-family:-apple-system,system-ui,sans-serif;font-size:14px}svg{max-width:100%;height:auto}</style>${head}</head><body>${body}</body></html>`;
}

async function workerSource(code: string): Promise<string> {
  const [{ transform }, preact, hooks] = await Promise.all([
    import("sucrase"),
    import("../node_modules/preact/dist/preact.umd.js?raw"),
    import("../node_modules/preact/hooks/dist/hooks.umd.js?raw"),
  ]);
  const compiled = transform(code, {
    transforms: ["typescript", "jsx", "imports"],
    jsxPragma: "h",
    jsxFragmentPragma: "Fragment",
    production: true,
  }).code;
  return WORKER_SHIM + preact.default + hooks.default + workerApp(compiled);
}

let mermaidReady: Promise<typeof import("mermaid").default> | null = null;

async function mermaidSvg(code: string, id: string, dark: boolean) {
  mermaidReady ??= import("mermaid").then((m) => m.default);
  const mermaid = await mermaidReady;
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    theme: dark ? "dark" : "default",
  });
  return (await mermaid.render(`artifact-${id.replace(/\W/g, "")}`, code)).svg;
}

export async function buildDoc(
  kind: ArtifactKind,
  code: string,
  id: string,
  theme: Theme,
  frame: { token: string; state: unknown; version: string | null },
): Promise<{ doc: string; scripts: boolean }> {
  switch (kind) {
    case "html":
    case "svg":
      return { doc: page(CSP_STATIC, defuse(code), theme), scripts: false };
    case "mermaid":
      return {
        doc: page(
          CSP_STATIC,
          defuse(await mermaidSvg(code, id, theme.dark)),
          theme,
        ),
        scripts: false,
      };
    case "tsx": {
      const init = {
        state: frame.state,
        version: frame.version,
        theme: theme.tokens,
      };
      const host = hostScript(frame.token, init, await workerSource(code));
      return {
        doc: page(
          CSP_SCRIPTS,
          `<div id="root"></div>${host}${HEIGHT_SCRIPT}`,
          theme,
        ),
        scripts: true,
      };
    }
  }
}

export type ArtifactAction =
  | { name: "create_task"; title: string; due_at: string | null }
  | { name: "send_message"; text: string };

/** The only things an artifact may ask for. Anything else (or a malformed payload) is
 * refused: never an arbitrary API call. */
export function parseAction(
  name: unknown,
  payload: unknown,
): ArtifactAction | null {
  const p = (payload ?? {}) as Record<string, unknown>;
  if (name === "create_task") {
    const title = typeof p.title === "string" ? p.title.trim() : "";
    if (!title || title.length > 500) return null;
    let due_at: string | null = null;
    if (p.due_at != null) {
      const due = new Date(String(p.due_at));
      if (Number.isNaN(due.getTime())) return null;
      due_at = due.toISOString();
    }
    return { name, title, due_at };
  }
  if (name === "send_message") {
    const text = typeof p.text === "string" ? p.text.trim() : "";
    if (!text || text.length > 4000) return null;
    return { name, text };
  }
  return null;
}

function newToken(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function ArtifactView({
  stepId,
  spaceId,
  title,
  kind,
  code,
  initialState,
}: {
  stepId: string;
  spaceId: string;
  title: string;
  kind: ArtifactKind;
  code: string;
  initialState?: unknown;
}) {
  const [token] = useState(newToken);
  const saved = useArtifactState(stepId);
  const save = useSaveArtifactState(stepId);
  const createTask = useCreateTask();
  const send = useSendMessage(spaceId);
  const frame = useRef<HTMLIFrameElement>(null);
  // Latest state, read when the frame is (re)built; a save never rebuilds the frame.
  const latest = useRef<unknown>(undefined);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const [theme, setTheme] = useState(readTheme);
  const [doc, setDoc] = useState<{ doc: string; scripts: boolean } | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [source, setSource] = useState(false);
  const [wide, setWide] = useState(false);
  const [height, setHeight] = useState(
    kind === "svg" || kind === "mermaid" ? 360 : 240,
  );
  const [pending, setPending] = useState<ArtifactAction | null>(null);
  const [note, setNote] = useState<string | null>(null);
  // A second load of the same document means the frame navigated: stop it there.
  const [navigated, setNavigated] = useState(false);
  // Newest server version seen, and the version `latest` builds on (what a rebuilt frame
  // starts from; never what a save is checked against: the frame reports that itself).
  const seen = useRef("");
  const base = useRef<string | null>(null);
  // The frame's latest unsent edit with the version the frame says it made it on, and
  // whether a PUT of ours is on its way.
  const queued = useRef<{ state: unknown; base: string | null } | null>(null);
  const sending = useRef(false);
  // The frame's channel, and the iframe element it belongs to (one per document).
  const port = useRef<MessagePort | null>(null);
  const portOf = useRef<HTMLIFrameElement | null>(null);
  const ready = !saved.isPending;
  if (ready && latest.current === undefined) {
    latest.current = saved.data?.state ?? initialState ?? null;
    base.current = saved.data?.updated_at ?? null;
    seen.current = saved.data?.updated_at ?? "";
  }

  // Follow the app's theme (the <html data-theme> switch).
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(readTheme()));
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!ready) return;
    let live = true;
    setError(null);
    const start = { token, state: latest.current, version: base.current };
    buildDoc(kind, code, stepId, theme, start).then(
      (built) => live && setDoc(built),
      (e: unknown) =>
        live && setError(e instanceof Error ? e.message : String(e)),
    );
    return () => {
      live = false;
    };
  }, [ready, kind, code, stepId, theme, token]);

  // Puts a server version into the frame (over its channel only); the frame's own edits
  // name this version as their base only once it has applied it.
  const apply = (server: { state?: unknown; updated_at?: string | null }) => {
    if (!server.updated_at || server.updated_at === base.current) return;
    if (server.updated_at > seen.current) seen.current = server.updated_at;
    base.current = server.updated_at;
    latest.current = server.state;
    port.current?.postMessage({
      type: "state",
      state: server.state,
      version: server.updated_at,
    });
  };
  const applyRef = useRef(apply);
  applyRef.current = apply;

  const onFrameMessage = (data: Record<string, unknown> | null) => {
    if (data?.type === "save_state") {
      const size = JSON.stringify(data.state ?? null).length;
      if (size > MAX_STATE) {
        setNote(
          t(
            "저장하려는 내용이 너무 커서 저장하지 않았어요.",
            "Not saved. There's too much to save.",
          ),
        );
        return;
      }
      const made = typeof data.base === "string" ? data.base : null;
      latest.current = data.state;
      base.current = made;
      queued.current = { state: data.state, base: made };
      clearTimeout(timer.current);
      timer.current = setTimeout(() => flushRef.current(), 400);
    } else if (data?.type === "action") {
      const action = parseAction(data.name, data.payload);
      if (!action)
        setNote(
          t(
            `허용되지 않은 요청(${String(data.name)})을 막았어요.`,
            `Blocked a request that isn't allowed (${String(data.name)}).`,
          ),
        );
      // One request at a time: a frame can't stack prompts behind the open one.
      else setPending((open) => open ?? action);
    }
  };
  // Sends the queued edit (one PUT at a time) against the version it was made on.
  const flush = () => {
    const edit = queued.current;
    if (!edit || sending.current) return;
    queued.current = null;
    sending.current = true;
    save.mutate(
      { state: edit.state, expected: edit.base },
      {
        onSuccess: async (out) => {
          sending.current = false;
          if (!out.conflict) {
            const at = out.saved.updated_at ?? null;
            // Edits the frame made on top of this one now build on its new version.
            if (queued.current?.base === edit.base) queued.current.base = at;
            if (base.current === edit.base) base.current = at;
            if (at && at > seen.current) seen.current = at;
            // The frame moves to it too, unless it has applied a newer one meanwhile.
            port.current?.postMessage({
              type: "saved",
              version: at,
              base: edit.base,
            });
          } else {
            // Someone else saved first: take theirs instead of overwriting it.
            setNote(
              t(
                "다른 화면에서 바뀐 상태로 맞췄어요.",
                "Updated with a change from another screen.",
              ),
            );
            const fresh = await saved.refetch();
            if (fresh.data) applyRef.current(fresh.data);
          }
          flushRef.current();
        },
        onError: () => {
          sending.current = false;
          flushRef.current();
        },
      },
    );
  };
  const flushRef = useRef(flush);
  flushRef.current = flush;
  const onFrameRef = useRef(onFrameMessage);
  onFrameRef.current = onFrameMessage;

  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      // Only our own frame: a sandbox without allow-same-origin has the origin "null".
      const el = frame.current;
      if (e.origin !== "null" || !el || e.source !== el.contentWindow) return;
      const data = e.data as Record<string, unknown> | null;
      const h = data?.argosArtifactHeight;
      if (typeof h === "number" && Number.isFinite(h)) {
        setHeight(Math.max(80, Math.min(900, h)));
        return;
      }
      // The channel: once per frame element (document), with this frame's token.
      if (
        data?.argos !== token ||
        data.type !== "port" ||
        !e.ports[0] ||
        portOf.current === el // the host script sends it first; never again
      )
        return;
      port.current?.close();
      portOf.current = el;
      port.current = e.ports[0];
      port.current.onmessage = (m) =>
        onFrameRef.current(m.data as Record<string, unknown> | null);
    };
    window.addEventListener("message", onMessage);
    return () => {
      window.removeEventListener("message", onMessage);
      port.current?.close();
    };
  }, [token]);

  useEffect(() => () => clearTimeout(timer.current), []);

  // State saved elsewhere (another screen, over /ws): push it into the open frame.
  const server = saved.data;
  useEffect(() => {
    if (!server?.updated_at || server.updated_at <= seen.current) return;
    if (queued.current !== null || sending.current) {
      seen.current = server.updated_at; // our save will meet it as a conflict
      return;
    }
    applyRef.current(server);
  }, [server]);

  useEffect(() => {
    if (!wide) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setWide(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [wide]);

  const run = (action: ArtifactAction) => {
    setPending(null);
    if (action.name === "create_task")
      createTask.mutate(
        {
          space_id: spaceId,
          title: action.title,
          due_at: action.due_at,
          sourceStepId: stepId,
        },
        {
          onSuccess: () =>
            setNote(
              t(
                `할 일을 만들었어요: ‘${action.title}’`,
                `Created the task “${action.title}”.`,
              ),
            ),
          onError: (e) => setNote(e.message),
        },
      );
    else
      send.mutate(
        { body: action.text, sourceStepId: stepId },
        {
          onSuccess: () => setNote(t("메시지를 보냈어요.", "Message sent.")),
          onError: (e) => setNote(e.message),
        },
      );
  };

  const due =
    pending?.name === "create_task" &&
    pending.due_at &&
    new Date(pending.due_at).toLocaleString(
      locale(),
      t<Intl.DateTimeFormatOptions>(
        {},
        { dateStyle: "medium", timeStyle: "short", hourCycle: "h23" },
      ),
    );

  return (
    <figure
      aria-label={t(`아티팩트: ${title}`, `Artifact: ${title}`)}
      className={`m-0 flex flex-col overflow-hidden border border-line-soft bg-card ${
        wide
          ? "fixed inset-3 z-40 rounded-2xl shadow-2xl md:inset-8"
          : "rounded-2xl"
      }`}
    >
      <figcaption className="flex items-center gap-2 border-b border-line-soft px-3 py-2">
        <span className="min-w-0 grow truncate text-[13.5px] font-medium text-ink">
          {title}
        </span>
        <span className="rounded-full bg-inset px-2 py-px font-mono text-[12px] text-meta">
          {kind}
        </span>
        {save.isPending && (
          <span className="text-[12px] text-meta">
            {t("저장 중…", "Saving…")}
          </span>
        )}
        <button
          type="button"
          aria-pressed={source}
          onClick={() => setSource(!source)}
          className="h-7 cursor-pointer rounded-full px-2.5 text-[12px] text-text-3 hover:text-ink aria-pressed:bg-inset aria-pressed:text-ink"
        >
          {source ? t("미리보기", "Preview") : t("소스 보기", "View source")}
        </button>
        <button
          type="button"
          onClick={() => setWide(!wide)}
          className="h-7 cursor-pointer rounded-full px-2.5 text-[12px] text-text-3 hover:text-ink"
        >
          {wide ? t("작게 보기", "Collapse") : t("크게 보기", "Expand")}
        </button>
      </figcaption>
      {source ? (
        <pre className="m-0 max-h-96 overflow-auto bg-inset p-3 font-mono text-[12px] leading-[1.55] whitespace-pre-wrap text-text-2 select-text">
          {code}
        </pre>
      ) : error ? (
        <p role="alert" className="m-0 p-3 text-[12px] text-danger">
          {t(`그리지 못했어요: ${error}`, `Couldn't show it: ${error}`)}
        </p>
      ) : navigated ? (
        <p role="alert" className="m-0 p-3 text-[12px] text-danger">
          {t(
            "아티팩트가 다른 페이지로 이동하려 해서 멈췄어요.",
            "Stopped because the artifact tried to go to another page.",
          )}
        </p>
      ) : doc ? (
        <iframe
          ref={frame}
          // One element per document: a rebuilt document (theme) is a first load again.
          key={doc.doc}
          title={title}
          // Never allow-same-origin: the code must not reach Argos.
          sandbox={doc.scripts ? "allow-scripts" : ""}
          srcDoc={doc.doc}
          referrerPolicy="no-referrer"
          onLoad={(e) => {
            const el = e.currentTarget;
            el.dataset.loads = String(Number(el.dataset.loads ?? 0) + 1);
            if (el.dataset.loads !== "1") {
              // It moved: the channel dies with it, nothing more goes in.
              port.current?.close();
              port.current = null;
              setNavigated(true);
            }
          }}
          className={`w-full border-0 bg-card ${wide ? "flex-1" : "resize-y"}`}
          style={wide ? undefined : { height }}
        />
      ) : (
        <div className="h-24 animate-pulse bg-inset" aria-busy="true" />
      )}
      {note && (
        <p
          role="status"
          className="m-0 flex items-center gap-2 border-t border-line-soft px-3 py-1.5 text-[12px] text-meta"
        >
          <span className="grow">{note}</span>
          <button
            type="button"
            className="cursor-pointer text-meta hover:text-ink"
            aria-label={t("알림 닫기", "Dismiss")}
            onClick={() => setNote(null)}
          >
            ×
          </button>
        </p>
      )}
      <ConfirmDialog
        open={pending !== null}
        title={
          pending?.name === "create_task"
            ? t("할 일을 만들까요?", "Create this task?")
            : t("메시지를 보낼까요?", "Send this message?")
        }
        message={
          pending?.name === "create_task"
            ? t(
                `‘${title}’ 아티팩트가 ‘${pending.title}’ 할 일을 만들려고 해요${due ? ` (마감 ${due})` : ""}.`,
                `The artifact “${title}” wants to create the task “${pending.title}”${due ? ` (due ${due})` : ""}.`,
              )
            : pending?.name === "send_message"
              ? t(
                  `‘${title}’ 아티팩트가 이 스페이스에 메시지를 보내려고 해요: “${pending.text}”`,
                  `The artifact “${title}” wants to send a message in this space: “${pending.text}”`,
                )
              : ""
        }
        confirm={
          pending?.name === "create_task"
            ? t("할 일 만들기", "Create task")
            : t("보내기", "Send")
        }
        onClose={() => setPending(null)}
        onConfirm={() => pending && run(pending)}
      />
    </figure>
  );
}
