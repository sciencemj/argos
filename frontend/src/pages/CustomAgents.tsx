import { type FormEvent, useState } from "react";
import {
  type Agent,
  useAgentModels,
  useAgentTools,
  useImportAgent,
  useProviders,
  useSaveAgent,
} from "../api";
import { tr, tt } from "../i18n";
import { btn, Dialog, ErrorText, field, label, SelectMenu } from "../ui";

const KIND_TEXT = {
  read: tr("읽기"),
  write: tr("쓰기"),
  approval: tr("삭제 (허용해도 항상 사용자 승인)"),
} as const;

const AVATARS = [
  "🤖",
  "🎓",
  "📚",
  "🧠",
  "💡",
  "📝",
  "🔬",
  "🧪",
  "💻",
  "🛠️",
  "📊",
  "🗓️",
  "🎨",
  "🌱",
  "🐶",
  "🦉",
];

/** Claude Code and Codex: connections of their own (their sign-in, their adapter),
 * listed with the model connections. Anything else runs on a model connection in
 * Argos's own tool loop. */
const CLI_CONNECTIONS: {
  id: string;
  label: string;
  backend: Agent["backend"];
}[] = [
  { id: "claude-code", label: "Claude Code", backend: "claude_code" },
  { id: "codex", label: "Codex", backend: "codex" },
];
// A bot on the Hermes gateway (made or imported before) keeps it while edited.
const HERMES = { id: "hermes", label: "Hermes", backend: "hermes" } as const;

/** 봇 만들기 / 수정 (opened from the sidebar's 봇 +): one connection list (model
 * connections, Claude Code, Codex), its model, a system prompt and the Argos tools. */
export function BotDialog({
  agent,
  onClose,
  onImport,
}: {
  agent: Agent | null;
  onClose: () => void;
  /** Creating: also offer importing a YAML bot instead. */
  onImport?: () => void;
}) {
  const save = useSaveAgent();
  const tools = useAgentTools();
  const providers = useProviders();
  const providerList = providers.data ?? [];
  const defaultProvider = providerList.find((p) => p.is_default);
  const [name, setName] = useState(agent?.name ?? "");
  const [displayName, setDisplayName] = useState(agent?.display_name ?? "");
  const [avatar, setAvatar] = useState(agent?.avatar ?? "");
  const own =
    agent?.backend === "hermes"
      ? [...CLI_CONNECTIONS, HERMES]
      : CLI_CONNECTIONS;
  const [connection, setConnection] = useState<string>(
    own.find((c) => c.backend === agent?.backend)?.id ??
      agent?.provider_id ??
      "",
  );
  const [model, setModel] = useState(agent?.model ?? "");
  const [sendImages, setSendImages] = useState(agent?.send_images ?? false);
  const cli = own.find((c) => c.id === connection);
  // "" until the list loads: the default provider.
  const chosenProvider = cli
    ? undefined
    : (providerList.find((p) => p.id === connection) ?? defaultProvider);
  // A bot made before (backend "ollama") keeps calling tools through MCP.
  const backend: Agent["backend"] = cli
    ? cli.backend
    : agent?.backend === "ollama"
      ? "ollama"
      : "native";
  const native = backend === "native";
  const openai = chosenProvider?.kind === "openai";
  const [prompt, setPrompt] = useState(agent?.system_prompt ?? "");
  const [allowed, setAllowed] = useState<string[]>(agent?.tools ?? []);
  // Native-only tools are hidden for bots that call tools through MCP.
  const visibleTools = (tools.data ?? []).filter(
    (t) => native || !t.native_only,
  );

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(
      {
        editing: agent?.name,
        // Renaming keeps the agent, its DM and its runs; only the @handle changes.
        name: agent && name.trim() === agent.name ? undefined : name.trim(),
        display_name: displayName.trim(),
        avatar: avatar.trim() || null,
        backend,
        model: model.trim() || null,
        system_prompt: prompt.trim() || null,
        tools: allowed,
        // /ask channels are set in each channel's settings, not here.
        provider_id:
          chosenProvider && !chosenProvider.is_default
            ? chosenProvider.id
            : null,
        send_images: openai && sendImages,
      },
      { onSuccess: onClose },
    );
  };

  return (
    <Dialog
      open
      onClose={onClose}
      title={agent ? tt`@${agent.name} 수정` : tr("봇 만들기")}
      wide
    >
      <form
        onSubmit={submit}
        className="flex max-h-[70vh] flex-col gap-4 overflow-y-auto pr-1"
      >
        <div className="grid grid-cols-[1fr_1fr_80px] gap-3">
          <label className="flex flex-col gap-1">
            <span className={label}>{tr("@이름")}</span>
            <input
              className={`${field} font-mono`}
              value={name}
              onChange={(e) => setName(e.target.value.toLowerCase())}
              placeholder="tutor"
              required
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className={label}>{tr("표시 이름")}</span>
            <input
              className={field}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder={tr("과목 튜터")}
              required
            />
          </label>
          <div className="flex flex-col gap-1">
            <span className={label}>{tr("아바타")}</span>
            <SelectMenu
              ariaLabel={tr("아바타")}
              className={field}
              value={avatar}
              onChange={setAvatar}
              menuWidth={180}
              options={[
                { value: "", label: tr("기본", "Default") },
                // One saved before (typed in by hand) stays pickable.
                ...(avatar && !AVATARS.includes(avatar) ? [avatar] : [])
                  .concat(AVATARS)
                  .map((a) => ({ value: a, label: a })),
              ]}
            />
          </div>
        </div>
        <div className="grid grid-cols-2 items-start gap-3">
          <label className="flex flex-col gap-1">
            <span className={label}>{tr("모델 연결")}</span>
            <SelectMenu
              className={field}
              value={cli?.id ?? chosenProvider?.id ?? ""}
              onChange={(value) => {
                setConnection(value);
                setModel("");
              }}
              options={[
                ...providerList.map((p) => ({ value: p.id, label: p.name })),
                ...own.map((c) => ({
                  value: c.id,
                  label: c.label,
                })),
              ]}
            />
          </label>
          <ModelField
            backend={backend}
            providerId={chosenProvider?.id}
            value={model}
            onChange={setModel}
          />
        </div>
        {openai && (
          <label className="flex items-center gap-2 text-[13px] text-text-2">
            <input
              type="checkbox"
              className="accent-[var(--ink)]"
              checked={sendImages}
              onChange={(e) => setSendImages(e.target.checked)}
            />
            {tr("이미지 보내기")}
          </label>
        )}
        <label className="flex flex-col gap-1">
          <span className={label}>
            {tr("시스템 프롬프트 (역할·말투·규칙)")}
          </span>
          <textarea
            rows={5}
            className={`${field} h-auto resize-y py-2 text-[13.5px]`}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder={tr(
              "채널 과목의 볼트 노트를 근거로, 개념을 예시와 함께 짧게 설명하는 튜터다.",
            )}
          />
        </label>
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className={`${label} mb-1`}>
            {tr("쓸 수 있는 Argos 도구")}
          </legend>
          {native && (
            <p className="m-0 text-[12px] text-text-3">
              {tr(
                "쓰기·명령 실행은 채널의 권한 모드(Auto-Edit / Ask)에 따라 대화 안에서 승인을 받아요.",
                "Writes and commands ask for approval in the chat, following the channel's mode (Auto-Edit / Ask).",
              )}
            </p>
          )}
          {(["read", "write", "approval"] as const).map((kind) => (
            <ToolSection
              key={kind}
              kind={kind}
              tools={visibleTools.filter((t) => t.kind === kind)}
              allowed={allowed}
              onChange={setAllowed}
            />
          ))}
          {visibleTools.length > 0 &&
            !visibleTools.some((t) => allowed.includes(t.name)) && (
              <p className="m-0 text-[12px] text-warn">
                {tr(
                  "도구를 하나도 고르지 않았어요. 이 봇은 대화만 하고 할 일·일정·노트를 읽거나 쓰지 못해요.",
                  "No tools selected. This bot can only chat; it cannot read or change tasks, events or notes.",
                )}
              </p>
            )}
        </fieldset>
        <ErrorText error={save.error} />
        <div className="flex justify-end gap-2">
          {onImport && (
            <button
              type="button"
              className={`${btn.ghost} mr-auto`}
              onClick={onImport}
            >
              {tr("YAML 가져오기")}
            </button>
          )}
          <button type="button" className={btn.ghost} onClick={onClose}>
            {tr("취소")}
          </button>
          <button type="submit" className={btn.cta} disabled={save.isPending}>
            {agent ? tr("저장") : tr("만들기")}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

type AgentTool = NonNullable<ReturnType<typeof useAgentTools>["data"]>[number];

/** One kind of Argos tool (읽기 / 쓰기 / 삭제), folded to a line: select all or none,
 * how many are on, and the single tools once opened. */
function ToolSection({
  kind,
  tools,
  allowed,
  onChange,
}: {
  kind: keyof typeof KIND_TEXT;
  tools: AgentTool[];
  allowed: string[];
  onChange: (allowed: string[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const names = tools.map((t) => t.name);
  const on = names.filter((n) => allowed.includes(n)).length;
  const toggle = (name: string) =>
    onChange(
      allowed.includes(name)
        ? allowed.filter((v) => v !== name)
        : [...allowed, name],
    );
  if (!tools.length) return null;
  return (
    <div className="flex flex-col gap-1.5 rounded-xl border border-line-soft px-3 py-2">
      <div className="flex items-center gap-2">
        <input
          type="checkbox"
          className="accent-[var(--ink)]"
          aria-label={tt`${KIND_TEXT[kind]} 모두 선택`}
          checked={on === names.length}
          ref={(el) => {
            if (el) el.indeterminate = on > 0 && on < names.length;
          }}
          onChange={() =>
            onChange(
              on === names.length
                ? allowed.filter((v) => !names.includes(v))
                : [...allowed.filter((v) => !names.includes(v)), ...names],
            )
          }
        />
        <span className="grow text-[12.5px] text-text-2">
          {KIND_TEXT[kind]}
        </span>
        <span className="font-mono text-[11.5px] text-meta">
          {on}/{names.length}
        </span>
        <button
          type="button"
          aria-expanded={open}
          aria-label={tt`${KIND_TEXT[kind]} 도구 펼치기`}
          className="flex size-6 cursor-pointer items-center justify-center rounded-full text-meta hover:bg-inset hover:text-ink"
          onClick={() => setOpen(!open)}
        >
          <span
            aria-hidden
            className={`transition-transform ${open ? "rotate-90" : ""}`}
          >
            ›
          </span>
        </button>
      </div>
      {open && (
        <div className="flex flex-wrap gap-1.5">
          {tools.map((t) => (
            <label
              key={t.name}
              title={t.description}
              className={`flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[11.5px] ${allowed.includes(t.name) ? "border-line bg-inset text-ink" : "border-line-soft text-text-3"}`}
            >
              <input
                type="checkbox"
                className="accent-[var(--ink)]"
                checked={allowed.includes(t.name)}
                onChange={() => toggle(t.name)}
              />
              {t.name}
              {t.source.startsWith("plugin:") && (
                <span className="rounded-full bg-inset px-1.5 font-sans text-[10px] text-meta">
                  {tt`플러그인 ${t.source.slice(7)}`}
                </span>
              )}
              {t.native_only && !t.source.startsWith("plugin:") && (
                <span className="rounded-full bg-inset px-1.5 font-sans text-[10px] text-meta">
                  {tr("하네스", "harness")}
                </span>
              )}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

/** The models the chosen backend lists (Claude Code's /model list, Codex's model list,
 * installed Ollama models), or free text when it cannot list them. */
function ModelField({
  backend,
  providerId,
  value,
  onChange,
}: {
  backend: string;
  providerId?: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const models = useAgentModels(backend, providerId);
  const list = models.data?.models ?? [];
  const byDefault = list.find((m) => m.default);
  const known = list.some((m) => m.id === value);
  const selected = list.find((m) => m.id === value);
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor="agent-model" className={label}>
        {tr("모델")}
      </label>
      {list.length > 0 ? (
        <SelectMenu
          id="agent-model"
          className={field}
          value={value}
          onChange={(value) => onChange(value)}
          options={[
            {
              value: "",
              label: (
                <>
                  {tr("기본값")}
                  {byDefault ? ` (${byDefault.label})` : ""}
                </>
              ),
            },
            ...list.map((m) => ({
              value: m.id,
              label: (
                <>
                  {m.label}
                  {m.label !== m.id ? ` · ${m.id}` : ""}
                </>
              ),
            })),
            ...(value && !known
              ? [
                  {
                    value: value,
                    label: (
                      <>
                        {value} {tr("(목록에 없음)") + " "}
                      </>
                    ),
                  },
                ]
              : []),
          ]}
        />
      ) : (
        <input
          id="agent-model"
          className={`${field} font-mono text-[13px]`}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={
            models.isLoading
              ? tr("모델 목록을 불러오는 중…")
              : tr("비우면 기본값")
          }
        />
      )}
      <span className="text-[11.5px] text-meta">
        {models.isLoading
          ? tr("모델 목록을 불러오는 중…")
          : models.data?.error
            ? models.data.error
            : (selected?.description ?? tt`${list.length}개 모델`)}
      </span>
    </div>
  );
}

export function ImportDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const importer = useImportAgent();
  const [text, setText] = useState("");
  return (
    <Dialog open={open} onClose={onClose} title={tr("YAML 가져오기")}>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          importer.mutate(text, {
            onSuccess: () => {
              setText("");
              onClose();
            },
          });
        }}
      >
        <input
          type="file"
          accept=".yaml,.yml,text/yaml"
          aria-label={tr("YAML 파일")}
          className="text-[12.5px] text-text-3"
          onChange={(e) => void e.target.files?.[0]?.text().then(setText)}
        />
        <textarea
          rows={10}
          aria-label={tr("YAML 내용")}
          className={`${field} h-auto resize-y py-2 font-mono text-[12px]`}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={tr(
            "name: tutor\ndisplay_name: 과목 튜터\nbackend: llm\ntools: [search_notes]",
          )}
        />
        <ErrorText error={importer.error} />
        <div className="flex justify-end gap-2">
          <button type="button" className={btn.ghost} onClick={onClose}>
            {tr("취소")}
          </button>
          <button
            type="submit"
            className={btn.cta}
            disabled={!text.trim() || importer.isPending}
          >
            {tr("가져오기")}
          </button>
        </div>
      </form>
    </Dialog>
  );
}
