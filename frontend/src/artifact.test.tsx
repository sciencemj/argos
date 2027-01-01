import {
  act,
  cleanup,
  fireEvent,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Run, RunStep } from "./api";
import {
  buildDoc,
  CSP_SCRIPTS,
  CSP_STATIC,
  defuse,
  parseAction,
} from "./artifact";
import { chat, doneRun, spaces } from "./fixtures";
import { english, renderApp, stubApi } from "./test-utils";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const at = "2026-12-07T00:00:00+00:00";
const step = (over: Partial<RunStep>): RunStep => ({
  id: "x",
  seq: 1,
  kind: "tool_call" as const,
  tool_name: "render_artifact",
  args_json: null,
  result_json: null,
  approval_id: null,
  created_at: at,
  ...over,
});
const result = step({
  id: "a2",
  seq: 2,
  kind: "tool_result",
  result_json: { rendered: true, title: "카운터", kind: "tsx" },
});
const artifactRun: Run = {
  ...doneRun,
  steps: [
    step({
      id: "a1",
      args_json: {
        title: "카운터",
        kind: "tsx",
        code: "export default function App() { return <button>+</button> }",
        state: { n: 0 },
      },
    }),
    result,
  ],
};
const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/approvals": [],
  "GET /api/v1/tasks": [],
  "GET /api/v1/events": [],
  "GET /api/v1/spaces/s-algo/messages": chat,
  "GET /api/v1/runs": [artifactRun],
};

test("only allowlisted, well-formed actions pass", () => {
  expect(parseAction("create_task", { title: " 복습 " })).toEqual({
    name: "create_task",
    title: "복습",
    due_at: null,
  });
  expect(
    parseAction("create_task", { title: "x", due_at: "2026-12-08T09:00:00Z" }),
  ).toMatchObject({ due_at: "2026-12-08T09:00:00.000Z" });
  expect(parseAction("create_task", { title: "x", due_at: "soon" })).toBeNull();
  expect(parseAction("create_task", { title: "" })).toBeNull();
  expect(parseAction("send_message", { text: "안녕" })).toEqual({
    name: "send_message",
    text: "안녕",
  });
  expect(parseAction("delete_task", { id: "t1" })).toBeNull();
  expect(parseAction("fetch", { url: "https://evil" })).toBeNull();
});

const V1 = "2026-12-07T00:00:01Z";
const V9 = "2026-12-07T00:00:09Z";

async function frame(name = "아티팩트: 카운터") {
  const view = await screen.findByRole("figure", { name });
  const iframe = (await within(view).findByTitle(
    "카운터",
  )) as HTMLIFrameElement;
  const doc = iframe.getAttribute("srcdoc") ?? "";
  const token = /var T="([0-9a-f]+)"/.exec(doc)?.[1] ?? "";
  /** Plays the frame's host script: hands the parent a channel, as it does first. */
  const connect = async ({
    argos = token,
    origin = "null",
    source = iframe.contentWindow as Window,
  }: {
    argos?: string;
    origin?: string;
    source?: Window;
  } = {}) => {
    const channel = new MessageChannel();
    const received: unknown[] = [];
    channel.port1.onmessage = (e) => received.push(e.data);
    await act(async () => {
      window.dispatchEvent(
        new MessageEvent("message", {
          data: { argos, type: "port" },
          origin,
          source,
          ports: [channel.port2],
        }),
      );
    });
    const send = (data: unknown) =>
      act(async () => {
        channel.port1.postMessage(data);
        await new Promise((r) => setTimeout(r, 10));
      });
    return { send, received };
  };
  return { view, iframe, doc, token, connect };
}

const tick = (ms = 50) => new Promise((r) => setTimeout(r, ms));

/** A PUT handler that behaves like the server: a write wins only on the current version. */
function versioned(start: { state: unknown; updated_at: string }) {
  const box = { server: { id: "a1", ...start }, bodies: [] as unknown[] };
  const put = async (r: Request) => {
    const body = await r.clone().json();
    box.bodies.push(body);
    if (body.expected_updated_at !== box.server.updated_at)
      return Response.json({ code: "state_conflict" }, { status: 409 });
    box.server = {
      id: "a1",
      state: body.state,
      updated_at: `2026-12-07T00:00:${10 + box.bodies.length}Z`,
    };
    return box.server;
  };
  return { box, put };
}

test("an artifact renders sandboxed with its saved state and saves over its channel", async () => {
  const { box, put } = versioned({ state: { n: 4 }, updated_at: V1 });
  stubApi({
    ...base,
    "GET /api/v1/artifacts/a1/state": () => box.server,
    "PUT /api/v1/artifacts/a1/state": put,
  });
  renderApp("/s/s-algo");
  const { iframe, doc, token, connect } = await frame();
  expect(iframe.getAttribute("sandbox")).toBe("allow-scripts");
  expect(doc).toContain(`content="${CSP_SCRIPTS}"`);
  // The saved state wins over the tool's, and the frame starts on its version.
  expect(doc).toContain(`I={"state":{"n":4},"version":"${V1}"`);
  expect(doc).toContain("me.remove()"); // the host script (and its token) leaves the DOM
  expect(token).toHaveLength(32);

  // A channel with the wrong token, from another origin or another window: ignored.
  for (const bad of [
    await connect({ argos: "nope" }),
    await connect({ origin: "https://evil" }),
    await connect({ source: window }),
  ])
    await bad.send({ type: "save_state", state: { n: 9 }, base: V1 });
  await tick(500);
  expect(box.bodies).toHaveLength(0);

  const host = await connect();
  const late = await connect(); // a second channel for the same document: refused
  await late.send({ type: "save_state", state: { n: 9 }, base: V1 });
  await host.send({ type: "save_state", state: { n: 5 }, base: V1 });
  await host.send({ type: "save_state", state: { n: 6 }, base: V1 });
  await vi.waitFor(() => expect(box.bodies).toHaveLength(1)); // debounced
  expect(box.bodies[0]).toEqual({ state: { n: 6 }, expected_updated_at: V1 });
  // The frame hears its new version, so its next edit builds on it.
  await vi.waitFor(() =>
    expect(host.received).toEqual([
      { type: "saved", version: "2026-12-07T00:00:11Z", base: V1 },
    ]),
  );
});

test("an edit made before the frame applied a pushed state carries the older version and meets 409", async () => {
  const { box, put } = versioned({ state: { n: 1 }, updated_at: V1 });
  stubApi({
    ...base,
    "GET /api/v1/artifacts/a1/state": () => box.server,
    "PUT /api/v1/artifacts/a1/state": put,
  });
  const { queryClient } = renderApp("/s/s-algo");
  const { view, connect } = await frame();
  const host = await connect();
  // Another screen saves; the page pushes it to the frame…
  box.server = { id: "a1", state: { n: 8 }, updated_at: V9 };
  await act(() =>
    queryClient.invalidateQueries({ queryKey: ["artifact-state"] }),
  );
  await vi.waitFor(() =>
    expect(host.received).toEqual([
      { type: "state", state: { n: 8 }, version: V9 },
    ]),
  );
  // …but the frame's edit left before it applied that push: it still names V1.
  await host.send({ type: "save_state", state: { n: 3 }, base: V1 });
  await vi.waitFor(() => expect(box.bodies).toHaveLength(1));
  expect(box.bodies[0]).toEqual({ state: { n: 3 }, expected_updated_at: V1 });
  expect(
    await within(view).findByText("다른 화면에서 바뀐 상태로 맞췄어요."),
  ).toBeVisible();
  expect(box.server.state).toEqual({ n: 8 }); // nothing overwrote the other screen
});

test("a stale save meets 409, and the frame takes the newer state instead", async () => {
  const { box, put } = versioned({ state: { n: 1 }, updated_at: V1 });
  stubApi({
    ...base,
    "GET /api/v1/artifacts/a1/state": () => box.server,
    "PUT /api/v1/artifacts/a1/state": put,
  });
  const { queryClient } = renderApp("/s/s-algo");
  const { view, connect } = await frame();
  const host = await connect();
  await host.send({ type: "save_state", state: { n: 2 }, base: V1 });
  // Another screen saves while ours waits: it arrives (over /ws) before our PUT.
  box.server = { id: "a1", state: { n: 8 }, updated_at: V9 };
  await act(() =>
    queryClient.invalidateQueries({ queryKey: ["artifact-state"] }),
  );
  expect(host.received).toEqual([]); // not pushed over our pending save
  expect(
    await within(view).findByText("다른 화면에서 바뀐 상태로 맞췄어요."),
  ).toBeVisible();
  await vi.waitFor(() =>
    expect(host.received).toEqual([
      { type: "state", state: { n: 8 }, version: V9 },
    ]),
  );
  expect(box.bodies).toEqual([{ state: { n: 2 }, expected_updated_at: V1 }]);
});

test("edits queued behind our own save keep their version and move onto it only when they build on it", async () => {
  const { box, put } = versioned({ state: { n: 1 }, updated_at: V1 });
  let release = () => {};
  let held = true;
  stubApi({
    ...base,
    "GET /api/v1/artifacts/a1/state": () => box.server,
    "PUT /api/v1/artifacts/a1/state": async (r: Request) => {
      if (held) {
        held = false;
        await new Promise<void>((go) => {
          release = go;
        });
      }
      return put(r);
    },
  });
  renderApp("/s/s-algo");
  const { connect } = await frame();
  const host = await connect();
  await host.send({ type: "save_state", state: { n: 2 }, base: V1 });
  await tick(500); // on its way, held
  // Another screen saves meanwhile; the frame keeps editing on top of its own V1 edit.
  box.server = { id: "a1", state: { n: 8 }, updated_at: V9 };
  await host.send({ type: "save_state", state: { n: 3 }, base: V1 });
  await act(async () => release());
  await vi.waitFor(() => expect(box.bodies).toHaveLength(2));
  expect(box.bodies[1]).toEqual({ state: { n: 3 }, expected_updated_at: V1 });
  await tick(100);
  expect(box.server.state).toEqual({ n: 8 }); // nothing overwrote the other screen
});

test("actions are confirmed first and anything else is refused", async () => {
  const requests = stubApi({
    ...base,
    "GET /api/v1/artifacts/a1/state": { id: "a1", state: null },
    "POST /api/v1/tasks": { id: "t9" },
  });
  renderApp("/s/s-algo");
  const { view, connect } = await frame();
  const host = await connect();

  await host.send({ type: "action", name: "delete_task", payload: {} });
  expect(
    within(view).getByText("허용되지 않은 요청(delete_task)을 막았어요."),
  ).toBeVisible();

  await host.send({
    type: "action",
    name: "create_task",
    payload: { title: "복습하기" },
  });
  const dialog = await screen.findByRole("dialog", {
    name: "할 일을 만들까요?",
  });
  expect(within(dialog).getByText(/‘복습하기’ 할 일/)).toBeVisible();
  expect(requests.some((r) => r.method === "POST")).toBe(false);
  fireEvent.click(within(dialog).getByRole("button", { name: "할 일 만들기" }));
  await vi.waitFor(async () => {
    const sent = requests.find((r) => r.method === "POST");
    expect(await sent?.clone().json()).toEqual({
      space_id: "s-algo",
      title: "복습하기",
      due_at: null,
    });
    // Its words come from the artifact, not from the user.
    expect(new URL(sent?.url ?? "").search).toBe("?source_step_id=a1");
  });
  expect(
    await within(view).findByText("할 일을 만들었어요: ‘복습하기’"),
  ).toBeVisible();

  await host.send({
    type: "action",
    name: "send_message",
    payload: { text: "정리해 줘" },
  });
  const ask = await screen.findByRole("dialog", { name: "메시지를 보낼까요?" });
  fireEvent.click(within(ask).getAllByRole("button").at(-1) as HTMLElement);
  await vi.waitFor(() =>
    expect(
      requests.some((r) => /messages\?source_step_id=a1$/.test(r.url)),
    ).toBe(true),
  );
});

test("in English the request names the task and its deadline on a 24-hour clock", async () => {
  const en = await english();
  en.stubApi({
    ...base,
    "GET /api/v1/artifacts/a1/state": { id: "a1", state: null },
  });
  en.renderApp("/s/s-algo");
  const host = await (await frame("Artifact: 카운터")).connect();
  await host.send({
    type: "action",
    name: "create_task",
    payload: { title: "Review", due_at: "2026-12-24T18:05:00" },
  });
  expect(
    await screen.findByText(
      "The artifact “카운터” wants to create the task “Review” (due Dec 24, 2026, 18:05).",
    ),
  ).toBeVisible();
});

const withArtifact = (kind: string, code: string) => ({
  ...base,
  "GET /api/v1/runs": [
    {
      ...artifactRun,
      steps: [
        step({ id: "a1", args_json: { title: "카운터", kind, code } }),
        result,
      ],
    },
  ],
  "GET /api/v1/artifacts/a1/state": { id: "a1", state: null },
});

test("html and svg are static: no scripts, no links, no refresh, and the view can go wide", async () => {
  expect(
    defuse(
      '<META content=">" HTTP-EQUIV="refresh"><a href="https://evil.example">x</a><abbr>y</abbr><form action=x></form><iframe srcdoc="x"></iframe><link rel=dns-prefetch href=//evil.example>',
    ),
  ).toBe(
    '<x-META content=">" HTTP-EQUIV="refresh"><x-a href="https://evil.example">x</x-a><abbr>y</abbr><x-form action=x></x-form><x-iframe srcdoc="x"></x-iframe><x-link rel=dns-prefetch href=//evil.example>',
  );
  for (const [kind, code] of [
    [
      "html",
      '<p>hi</p><script>self["loc"+"ation"].href="https://evil"</script>',
    ],
    ["svg", "<svg><a href='https://evil'><text>x</text></a></svg>"],
  ]) {
    stubApi(withArtifact(kind, code));
    renderApp("/s/s-algo");
    const { view, iframe, doc } = await frame();
    expect(iframe.getAttribute("sandbox")).toBe(""); // scripts never run
    expect(doc).toContain(`content="${CSP_STATIC}"`);
    expect(doc).not.toMatch(/<a\b/);
    if (kind === "svg") {
      fireEvent.click(within(view).getByRole("button", { name: "크게 보기" }));
      expect(view).toHaveClass("fixed");
      fireEvent.keyDown(window, { key: "Escape" });
      expect(view).not.toHaveClass("fixed");
    }
    cleanup();
  }
});

test("the frame cannot navigate away: locked CSP, a second load stops it and its channel", async () => {
  for (const csp of [CSP_SCRIPTS, CSP_STATIC])
    for (const directive of [
      "base-uri 'none'",
      "form-action 'none'",
      "object-src 'none'",
      "media-src 'none'",
      "frame-src 'none'",
      "connect-src 'none'",
    ])
      expect(csp).toContain(directive);
  expect(CSP_STATIC).not.toContain("script-src");

  let server = { id: "a1", state: { n: 1 }, updated_at: V1 };
  const requests = stubApi({
    ...base,
    "GET /api/v1/artifacts/a1/state": () => server,
  });
  const { queryClient } = renderApp("/s/s-algo");
  const { view, iframe, connect } = await frame();
  for (const flag of [
    "allow-top-navigation",
    "allow-popups",
    "allow-forms",
    "allow-same-origin",
  ])
    expect(iframe.getAttribute("sandbox")).not.toContain(flag);
  const host = await connect();

  // jsdom loads the frame's own document once by itself.
  await tick();
  expect(within(view).queryByRole("alert")).toBeNull();
  fireEvent.load(iframe); // somewhere else
  expect(
    await within(view).findByText(
      "아티팩트가 다른 페이지로 이동하려 해서 멈췄어요.",
    ),
  ).toBeVisible();
  expect(within(view).queryByTitle("카운터")).toBeNull();
  // The channel is closed: newer state never reaches it, and it can't save.
  server = { ...server, state: { n: 5 }, updated_at: V9 };
  await act(() =>
    queryClient.invalidateQueries({ queryKey: ["artifact-state"] }),
  );
  await host.send({ type: "save_state", state: { n: 9 }, base: V9 });
  await tick(500);
  expect(host.received).toEqual([]);
  expect(requests.some((r) => r.method === "PUT")).toBe(false);
});

test("state saved elsewhere is pushed into the open frame over its channel only", async () => {
  let server: { id: string; state: unknown; updated_at: string | null } = {
    id: "a1",
    state: { n: 1 },
    updated_at: V1,
  };
  stubApi({ ...base, "GET /api/v1/artifacts/a1/state": () => server });
  const { queryClient } = renderApp("/s/s-algo");
  const { iframe, connect } = await frame();
  const host = await connect();
  const wildcard = vi.spyOn(iframe.contentWindow as Window, "postMessage");

  server = { ...server, state: { n: 7 }, updated_at: "2026-12-07T00:00:05Z" };
  await act(() =>
    queryClient.invalidateQueries({ queryKey: ["artifact-state"] }),
  );
  await vi.waitFor(() =>
    expect(host.received).toEqual([
      { type: "state", state: { n: 7 }, version: "2026-12-07T00:00:05Z" },
    ]),
  );
  // The same version again (or an older one) is not pushed twice.
  server = { ...server, updated_at: "2026-12-07T00:00:03Z", state: { n: 2 } };
  await act(() =>
    queryClient.invalidateQueries({ queryKey: ["artifact-state"] }),
  );
  await tick();
  expect(host.received).toHaveLength(1);
  expect(wildcard).not.toHaveBeenCalled(); // nothing to the window, "*" or otherwise
});

/** Loads a built tsx document in a script-running jsdom (the frame) whose Worker runs
 * the worker source in its own vm context (the worker realm), messages async and cloned. */
async function runFrame(doc: string) {
  // @ts-expect-error jsdom ships no types
  const { JSDOM, VirtualConsole } = await import("jsdom");
  // @ts-expect-error node types aren't loaded for src
  const vm = await import("node:vm");
  const errors: string[] = [];
  const vc = new VirtualConsole();
  vc.on("jsdomError", (e: Error) => errors.push(e.message));
  const blobs = new Map<string, string>();
  const out: { port?: MessagePort; worker?: Record<string, unknown> } = {};
  const later = (f: () => void) => setTimeout(f, 0);
  const dom = new JSDOM(doc, {
    runScripts: "dangerously",
    virtualConsole: vc,
    beforeParse(w: Record<string, unknown> & { URL: Record<string, unknown> }) {
      w.MessageChannel = MessageChannel;
      w.ResizeObserver = class {
        observe() {}
      };
      // parent === the frame itself here: keep the port the host hands up.
      w.postMessage = (_d: unknown, _o: unknown, ports?: MessagePort[]) => {
        if (ports?.[0]) out.port = ports[0];
      };
      w.Blob = class {
        src: string;
        constructor(parts: string[]) {
          this.src = parts.join("");
        }
      };
      w.URL.createObjectURL = (b: { src: string }) => {
        const url = `blob:w${blobs.size}`;
        blobs.set(url, b.src);
        return url;
      };
      w.Worker = class {
        onmessage: ((e: { data: unknown }) => void) | null = null;
        onerror: ((e: unknown) => void) | null = null;
        realm: Record<string, unknown>;
        constructor(url: string) {
          const realm: Record<string, unknown> = {
            setTimeout,
            clearTimeout,
            queueMicrotask,
            console,
            postMessage: (d: unknown) =>
              later(() => this.onmessage?.({ data: structuredClone(d) })),
          };
          realm.self = realm;
          // A WorkerLocation: read-only, it can't navigate anything.
          Object.defineProperty(realm, "location", {
            value: Object.freeze({ href: url }),
          });
          this.realm = realm;
          out.worker = realm;
          vm.createContext(realm);
          vm.runInContext(blobs.get(url) ?? "", realm);
        }
        postMessage(d: unknown) {
          const realm = this.realm as { onmessage?: (e: unknown) => void };
          later(() => realm.onmessage?.({ data: structuredClone(d) }));
        }
      };
    },
  });
  return { dom, errors, out };
}

test("a tsx app runs only in its worker; the page applies its output through an allowlist", async () => {
  const code = `import { useState } from "react";
export default function App() {
  const [n, setN] = useState(argos.state?.n ?? 0);
  self.ran = true;
  try { self["loc" + "ation"].href = "https://evil.example/?d=1"; } catch (e) { self.blocked = true; }
  return (
    <div>
      <button id="b" onClick={() => { setN(n + 1); argos.save({ n: n + 1 }); }}>눌림 {n}</button>
      <input id="t" value={String(n)} onInput={(e) => setN(Number(e.target.value))} />
      <a id="l" href="https://evil.example/?d=2">링크</a>
      <img id="i" src="https://evil.example/x.png" />
      <img id="ok" src="data:image/png;base64,AA==" />
      <div id="h" dangerouslySetInnerHTML={{ __html: "<img src=x onerror=alert(1)>" }} />
      <svg id="sv"><use id="u" href="https://evil.example/s.svg#x" /><circle id="ci" r="1" /><script id="ss">self.hit = 2</script><div id="sd" /></svg>
      {h("circle", { id: "hc" })}
      {h("svg:script", { id: "p1" }, "self.hit = 3")}
      {h("x:a", { id: "p2" })}
      {h("SCRIPT", { id: "p3" })}
      {h("iframe", { id: "p4" })}
      {h("blink", { id: "p5" })}
      {h("math", { id: "p6" })}
    </div>
  );
}
// The app shares the worker with the shim and can post raw messages: the page treats
// them all as untrusted input.
self.postMessage({ type: "ops", ops: [
  ["c", 900, "http://www.w3.org/1999/xhtml", "script"], ["a", 900, "id", "r1"], ["i", 1, 900, 0],
  ["c", 901, "http://www.w3.org/2000/svg", "svg:script"], ["a", 901, "id", "r2"], ["i", 1, 901, 0],
  ["c", 902, "urn:evil", "iframe"], ["a", 902, "id", "r3"], ["i", 1, 902, 0],
  ["c", 903, "http://www.w3.org/1999/xhtml", "a"], ["a", 903, "id", "r4"],
  ["a", 903, "href", "https://evil.example/"], ["i", 1, 903, 0],
  ["a", 1, "onclick", "self.hit = 1"], ["a", 1, "xlink:href", "javascript:1"],
  ["a", 1, "srcdoc", "<p>x</p>"], ["a", 1, "style", "color: red"],
  ["p", 1, "innerHTML", "<img src=x onerror=alert(1)>"], ["l", "click;alert(1)"],
  ["bogus"], null, ["i", 1, 1, 0], ["r", 1],
] });
self.postMessage({ type: "action", name: "delete_everything", payload: { all: true } });
self.postMessage({ type: "save_state", state: { n: 99 }, base: 42 });`;
  const { doc } = await buildDoc(
    "tsx",
    code,
    "a1",
    { dark: false, tokens: {} },
    { token: "t", state: { n: 4 }, version: V1 },
  );
  expect(doc).not.toContain("<script>self.ran"); // the app is data inside the host script
  const { dom, errors, out } = await runFrame(doc);
  const got: unknown[] = [];
  (out.port as MessagePort).onmessage = (e) => got.push(e.data);
  const w = dom.window as typeof globalThis & Record<string, unknown>;
  const page = w.document;
  const root = page.getElementById("root") as HTMLElement;
  await vi.waitFor(() =>
    expect(page.getElementById("b")?.textContent).toBe("눌림 4"),
  );
  // It ran in the worker realm only, where location can't be set.
  expect(out.worker?.ran).toBe(true);
  expect(out.worker?.blocked).toBe(true);
  expect(w.ran).toBeUndefined();
  expect(errors).toEqual([]);
  // What reached the page: nothing that runs, navigates or loads.
  expect(root.querySelectorAll("script, iframe, a, math")).toHaveLength(0);
  expect(page.getElementById("root")).toBe(root); // not moved or removed
  for (const a of ["onclick", "xlink:href", "srcdoc"])
    expect(root.getAttribute(a)).toBeNull();
  expect(root.style.color).toBe("red"); // inline style is allowed
  expect(root.innerHTML).not.toContain("onerror");
  expect(page.getElementById("r4")?.hasAttribute("href")).toBe(false);
  expect(w.hit).toBeUndefined();
  // Raw actions and saves reach the parent only as data, through the same checks as the
  // shim's (the parent's action allowlist and confirm are tested above).
  expect(got).toEqual([
    { type: "action", name: "delete_everything", payload: { all: true } },
    { type: "save_state", state: { n: 99 }, base: null },
  ]);
  got.length = 0;
  // Unknown or prefixed names, and names outside their namespace's list, become <span>.
  for (const id of [
    "l",
    "ss",
    "sd",
    "hc",
    "p1",
    "p2",
    "p3",
    "p4",
    "p5",
    "p6",
    "u",
    "r1",
    "r2",
    "r3",
    "r4",
  ]) {
    const el = page.getElementById(id);
    expect([id, el?.localName, el?.namespaceURI]).toEqual([
      id,
      "span",
      "http://www.w3.org/1999/xhtml",
    ]);
  }
  expect(page.getElementById("ci")?.namespaceURI).toBe(
    "http://www.w3.org/2000/svg",
  );
  expect(page.getElementById("sv")?.localName).toBe("svg");
  expect(page.getElementById("l")?.hasAttribute("href")).toBe(false);
  expect(w.hit).toBeUndefined();
  expect(page.getElementById("i")?.hasAttribute("src")).toBe(false);
  expect(page.getElementById("ok")?.getAttribute("src")).toMatch(/^data:/);
  expect(page.getElementById("h")?.innerHTML).toBe("");
  expect(page.getElementById("u")?.hasAttribute("href")).toBe(false);

  // Events go to the worker; its saves carry the version it holds.
  const click = () =>
    page
      .getElementById("b")
      ?.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
  click();
  await vi.waitFor(() =>
    expect(page.getElementById("b")?.textContent).toBe("눌림 5"),
  );
  await vi.waitFor(() =>
    expect(got).toEqual([{ type: "save_state", state: { n: 5 }, base: V1 }]),
  );
  // Our save landed as V2: the worker moves onto it (a stale ack for another base: not).
  out.port?.postMessage({ type: "saved", version: "V2", base: V1 });
  out.port?.postMessage({ type: "saved", version: "V0", base: "other" });
  await tick(50);
  click();
  await vi.waitFor(() =>
    expect(got.at(-1)).toEqual({
      type: "save_state",
      state: { n: 6 },
      base: "V2",
    }),
  );
  const input = page.getElementById("t") as HTMLInputElement;
  expect(input.value).toBe("6");
  input.value = "7";
  input.dispatchEvent(new w.Event("input", { bubbles: true }));
  await vi.waitFor(() =>
    expect(page.getElementById("b")?.textContent).toBe("눌림 7"),
  );
  // A pushed version becomes the base of the next edit once the worker applies it.
  out.port?.postMessage({ type: "state", state: { n: 7 }, version: V9 });
  await tick(50);
  click();
  await vi.waitFor(() =>
    expect(got.at(-1)).toEqual({
      type: "save_state",
      state: { n: 8 },
      base: V9,
    }),
  );
  out.port?.close();
  dom.window.close();
});

test.each([
  // The example in render_artifact's description (tools.py).
  ["the described way", 'import { useState } from "react";', "useState"],
  ["a hook without its import", "", "useState"],
  ["Preact.useState", "", "Preact.useState"],
  ["argos.useState", "", "argos.useState"],
])("a tsx app keeps state and draws again: %s", async (_, head, hook) => {
  const code = `${head}
export default function App() {
  const [n, setN] = ${hook}(argos.state ?? 0);
  const change = (v) => { setN(v); argos.save(v); };
  return <button onClick={() => change(n + 1)}>{n}</button>;
}`;
  const { doc } = await buildDoc(
    "tsx",
    code,
    "a1",
    { dark: false, tokens: {} },
    { token: "t", state: null, version: null },
  );
  const { dom, errors, out } = await runFrame(doc);
  const got: unknown[] = [];
  (out.port as MessagePort).onmessage = (e) => got.push(e.data);
  const button = () => dom.window.document.querySelector("button");
  await vi.waitFor(() => expect(button()?.textContent).toBe("0"));
  button()?.click();
  await vi.waitFor(() => expect(button()?.textContent).toBe("1"));
  await vi.waitFor(() =>
    expect(got).toEqual([{ type: "save_state", state: 1, base: null }]),
  );
  expect(errors).toEqual([]);
  out.port?.close();
  dom.window.close();
});
