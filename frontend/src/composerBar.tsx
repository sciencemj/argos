import { useEffect, useId, useRef, useState } from "react";
import { AgentAvatar } from "./agents";
import {
  type Agent,
  type Channel,
  type ChatEffort,
  type ChatModel,
  type PermissionMode,
  useChatModels,
  useChatSettings,
  useConfig,
  useSaveChatSettings,
  useUpdateChannel,
} from "./api";
import { tr, tt } from "./i18n";
import { CheckIcon, SearchIcon } from "./icons";
import { popover, SelectMenu, type SelectOption, useIsMobile } from "./ui";

/** The chat composer's bottom bar (v0.2, Orca-style): attach and permission mode on
 * the left; agent, context ring and send on the right. */

const pill =
  "h-8 max-w-full rounded-full border border-line-soft bg-inset px-3 text-[12.5px] font-medium text-text-2 outline-none hover:text-ink focus-visible:border-ink";

function ShieldMini() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      aria-hidden="true"
    >
      <path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z" />
    </svg>
  );
}

function PencilMini() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      aria-hidden="true"
    >
      <path d="M4 20h4L19 9l-4-4L4 16z" />
    </svg>
  );
}

const MODE_LABEL: Record<PermissionMode, string> = {
  auto_edit: "Auto-Edit",
  ask: "Ask",
};

/** The select's value for a channel that follows the app-wide mode. */
const INHERIT = "inherit";
type ModeChoice = PermissionMode | typeof INHERIT;

/** Auto-Edit / Ask for the native harness in this channel (stored on the channel), or
 * the app's default (`permission_mode` null) with the mode that is in effect. */
export function PermissionSelect({ channel }: { channel: Channel }) {
  const update = useUpdateChannel();
  const config = useConfig();
  const appMode: PermissionMode = config.data?.permission_mode ?? "auto_edit";
  const own = channel.permission_mode ?? null;
  const effective: PermissionMode = own ?? appMode;
  const narrow = useIsMobile(); // phones: "Auto" leaves room for the agent's name
  const short = (mode: PermissionMode) =>
    mode === "auto_edit" && narrow ? "Auto" : MODE_LABEL[mode];
  const options: SelectOption<ModeChoice>[] = [
    {
      value: INHERIT,
      label: tt`앱 기본값 따름 · ${MODE_LABEL[appMode]}`,
      text: tr("앱 기본값 따름", "Follow app default"),
      description: tr(
        "이 채널만의 설정 없이 앱 전체 기본값을 써요.",
        "No setting of its own: this channel uses the app-wide default.",
      ),
    },
    {
      value: "auto_edit",
      label: "Auto-Edit",
      icon: <PencilMini />,
      description: tr(
        "워크스페이스 안의 읽기·파일 편집은 자동으로 허용해요. 삭제·명령 실행은 승인을 받아요.",
        "Reads and file edits in the workspace run on their own; deletes and commands ask first.",
      ),
    },
    {
      value: "ask",
      label: "Ask",
      icon: <ShieldMini />,
      description: tr(
        "모든 편집·명령 전에 승인을 요청합니다.",
        "Asks before every edit and command.",
      ),
    },
  ];
  return (
    <span className="inline-flex min-w-0 shrink-0 items-center gap-1.5">
      <SelectMenu<ModeChoice>
        ariaLabel={tr("실행 권한", "Permissions")}
        value={own ?? INHERIT}
        options={options}
        placement="top"
        menuWidth={300}
        className={pill}
        disabled={update.isPending}
        renderValue={(o) =>
          o?.value === INHERIT
            ? tt`기본값 · ${short(effective)}`
            : short(o?.value === "ask" ? "ask" : "auto_edit")
        }
        onChange={(value) =>
          update.mutate({
            id: channel.id,
            permission_mode: value === INHERIT ? null : value,
          })
        }
      />
      {update.error && (
        <span
          role="alert"
          title={update.error.message}
          className="max-w-[180px] truncate text-[11.5px] text-danger"
        >
          {tr("권한을 바꾸지 못했어요", "Could not change it")}:{" "}
          {update.error.message}
        </span>
      )}
    </span>
  );
}

// Rough context windows by backend; a native/local model's is the smallest common one.
const WINDOW: Record<string, number> = {
  claude_code: 200_000,
  codex: 200_000,
  hermes: 128_000,
  native: 32_000,
  ollama: 32_000,
};
// What the agent gets besides the conversation: channel context (Settings.context_limit
// is 4000 characters), the system prompt and the tool schemas.
const SYSTEM_CHARS = 9_000;
const CHARS_PER_TOKEN = 3; // between English (~4) and Korean (~2)

export function contextUsage(
  chars: number,
  backend: string | undefined,
): { tokens: number; window: number; ratio: number } {
  const window = WINDOW[backend ?? ""] ?? 32_000;
  const tokens = Math.round((chars + SYSTEM_CHARS) / CHARS_PER_TOKEN);
  return { tokens, window, ratio: Math.min(1, tokens / window) };
}

const RING_FROM = 10; // percent

/** A ring showing roughly how much of the agent's context this conversation fills. */
export function ContextRing({
  chars,
  backend,
}: {
  chars: number;
  backend: string | undefined;
}) {
  const { tokens, window, ratio } = contextUsage(chars, backend);
  const percent = Math.round(ratio * 100);
  const tone =
    ratio >= 0.95 ? "text-danger" : ratio >= 0.8 ? "text-warn" : "text-meta";
  const radius = 8;
  const length = 2 * Math.PI * radius;
  const label = tt`약 ${tokens.toLocaleString()} / ${window.toLocaleString()} tokens · ${percent}%`;
  // Under 10% it says nothing useful and looks like a spinner next to Send.
  if (percent < RING_FROM) return null;
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className={`inline-flex h-8 shrink-0 items-center justify-center gap-1 max-md:h-6 ${tone}`}
    >
      <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
        <circle
          cx="10"
          cy="10"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeOpacity="0.2"
          strokeWidth="2.5"
        />
        <circle
          cx="10"
          cy="10"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeDasharray={`${Math.max(ratio * length, ratio > 0 ? 1.5 : 0)} ${length}`}
          transform="rotate(-90 10 10)"
        />
      </svg>
      <span aria-hidden className="font-mono text-[11px] max-md:hidden">
        {percent}%
      </span>
    </span>
  );
}

const EFFORTS: { value: ChatEffort; label: string }[] = [
  { value: "low", label: tr("낮음", "Low") },
  { value: "medium", label: tr("중간", "Medium") },
  { value: "high", label: tr("높음", "High") },
];

/** The models in `list` whose name or connection contains `query`, case-insensitive. */
/** A model id for people: "gemma4:e2b-mlx" → "Gemma4 e2b", "qwen3:latest" → "Qwen3".
 * Names that are not ids ("기본 모델", "Opus") come back as they are. */
export function modelName(id: string): string {
  const [name, tag = ""] = (id.split("/").pop() ?? id).split(":");
  const variant = tag.replace(/-mlx$|^latest$/, "");
  const head = name.charAt(0).toUpperCase() + name.slice(1);
  return variant ? `${head} ${variant}` : head;
}

export function filterModels(list: ChatModel[], query: string): ChatModel[] {
  const key = query.trim().toLowerCase();
  if (!key) return list;
  return list.filter(
    (m) =>
      m.model.toLowerCase().includes(key) ||
      (m.label ?? "").toLowerCase().includes(key) ||
      m.provider_name.toLowerCase().includes(key),
  );
}

/** Default chat's model (v0.2): what a message with no @mention runs on. The pill
 * opens the same chooser as Settings → 기본 채팅 모델: the pick is app-wide. */
export function ModelPicker() {
  const chat = useChatSettings();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    const onEscape = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", onEscape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", onEscape);
    };
  }, [open]);

  const data = chat.data;
  const model = data?.resolved_model;
  const effort = data?.effort_supported
    ? EFFORTS.find((e) => e.value === data?.effort)
    : undefined;
  return (
    <div ref={box} className="relative min-w-0 shrink">
      <button
        type="button"
        aria-label={tr("채팅 모델", "Chat model")}
        aria-expanded={open}
        title={
          data?.problem ??
          tr(
            "모든 채팅의 기본 모델 (설정 → 기본 채팅 모델과 같아요)",
            "The default model for every chat (same as Settings → Default chat model)",
          )
        }
        onClick={() => setOpen(!open)}
        className={`${pill} flex min-w-0 items-center gap-1.5 ${data?.problem ? "text-danger" : ""}`}
      >
        <span className="min-w-0 truncate">
          {model ?? tr("모델 고르기", "Pick a model")}
        </span>
        {model && effort && (
          <span className="shrink-0 text-meta">{effort.label}</span>
        )}
        <span aria-hidden className="shrink-0 text-meta">
          ⌄
        </span>
      </button>
      {open && (
        <div
          role="dialog"
          aria-label={tr("모델 고르기", "Pick a model")}
          className={`absolute right-0 bottom-10 z-30 flex w-[340px] max-w-[calc(100vw-32px)] flex-col overflow-hidden ${popover}`}
        >
          <ModelChooser autoFocus onPicked={() => setOpen(false)} />
        </div>
      )}
    </div>
  );
}

/** The one default-chat model chooser (composer popover and Settings): a search box,
 * every connection's models, "automatic" (the inbox classifier's connection), the
 * reasoning effort when the resolved connection uses it, and what a message runs on. */
export function ModelChooser({
  autoFocus = false,
  onPicked,
}: {
  autoFocus?: boolean;
  onPicked?: () => void;
}) {
  const chat = useChatSettings();
  const save = useSaveChatSettings();
  const [query, setQuery] = useState("");
  const models = useChatModels(true);
  const data = chat.data;
  const automatic = !data?.provider_id && !data?.model;
  const shown = filterModels(models.data?.models ?? [], query);
  const isCurrent = (m: ChatModel) =>
    !automatic &&
    m.model === data?.resolved_model &&
    m.provider_name === data?.provider_name;
  // Keyboard: ↑↓ move the highlight over the list, Enter picks it (Escape closes).
  const ids = useId();
  const [active, setActive] = useState(() =>
    Math.max((models.data?.models ?? []).findIndex(isCurrent), 0),
  );
  const highlighted = Math.min(active, Math.max(shown.length - 1, 0));
  const optionId = (i: number) => `${ids}-model-${i}`;
  const pick = (m: ChatModel | null) => {
    // The popover closes only once saved: a refused pick keeps it open with the error.
    save.mutate(
      m
        ? { provider_id: m.provider_id, model: m.model }
        : { provider_id: null, model: null },
      { onSuccess: () => onPicked?.() },
    );
  };
  useEffect(() => {
    document
      .getElementById(optionId(highlighted))
      ?.scrollIntoView?.({ block: "nearest" });
  });

  return (
    <div className="flex min-w-0 flex-col">
      <p className="m-0 border-b border-line-soft px-3 py-2 text-[11.5px] leading-snug text-meta">
        <span className="font-medium text-text-2">
          {tr("앱 전체 기본 모델", "App-wide default model")}
        </span>
        {" · "}
        {tr(
          "모든 채널의 채팅에 적용돼요. 봇(@이름)은 자기 모델을 써요.",
          "Applies to chats in every channel. Bots (@name) use their own model.",
        )}
      </p>
      <label className="flex items-center gap-2 border-b border-line-soft px-3 py-2.5 text-meta">
        <SearchIcon size={15} />
        <input
          // biome-ignore lint/a11y/noAutofocus: the picker opens to search
          autoFocus={autoFocus}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          role="combobox"
          aria-expanded
          aria-controls={`${ids}-models`}
          aria-activedescendant={
            shown.length ? optionId(highlighted) : undefined
          }
          onKeyDown={(e) => {
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              if (!shown.length) return;
              const step = e.key === "ArrowDown" ? 1 : -1;
              setActive((highlighted + step + shown.length) % shown.length);
            } else if (e.key === "Enter") {
              e.preventDefault();
              const m = shown[highlighted];
              if (m) pick(m);
            }
          }}
          placeholder={tr("모델 검색…", "Search models…")}
          aria-label={tr("모델 검색", "Search models")}
          className="min-w-0 grow border-0 bg-transparent p-0 text-[13.5px] text-ink outline-none placeholder:text-meta"
        />
      </label>
      <button
        type="button"
        aria-pressed={automatic}
        onClick={() => pick(null)}
        className="mx-1.5 mt-1.5 flex cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-left hover:bg-inset aria-pressed:bg-inset"
      >
        <span className="flex min-w-0 grow flex-col">
          <span className="truncate text-[13.5px] text-ink">
            {tr("자동", "Automatic")}
          </span>
          <span className="text-[11.5px] leading-snug text-meta">
            {tr(
              "인박스 분류 연결을 따라요 (채팅을 못 하는 모델이면 기본 연결)",
              "Follows the inbox classifier's connection (the default one if its model cannot chat)",
            )}
          </span>
        </span>
        {automatic && (
          <span className="shrink-0 text-ink">
            <CheckIcon size={15} />
          </span>
        )}
      </button>
      <div
        id={`${ids}-models`}
        role="listbox"
        aria-label={tr("모델", "Models")}
        className="flex max-h-[280px] flex-col gap-px overflow-y-auto p-1.5"
      >
        {models.isLoading && (
          <p className="m-0 px-3 py-2 text-[12.5px] text-meta">
            {tr("모델을 불러오는 중…", "Loading models…")}
          </p>
        )}
        {shown.map((m, i) => (
          <button
            key={`${m.provider_id}:${m.model}`}
            id={optionId(i)}
            type="button"
            role="option"
            tabIndex={-1}
            aria-selected={isCurrent(m)}
            data-active={i === highlighted || undefined}
            onMouseEnter={() => setActive(i)}
            onClick={() => pick(m)}
            className="flex cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-left hover:bg-inset aria-selected:bg-inset data-active:bg-inset data-active:ring-1 data-active:ring-line"
          >
            <span className="flex min-w-0 grow flex-col">
              <span className="truncate text-[13.5px] text-ink">
                {m.label ?? m.model}
              </span>
              <span className="truncate text-[11.5px] text-meta">
                {m.provider_name}
                {m.remote ? ` · ${tr("클라우드")}` : ""}
              </span>
            </span>
            {m.in_app && (
              <span
                title={tr(
                  "Argos 안에서 돌아요. 대화가 이 Mac 밖으로 나가지 않아요",
                  "Runs inside Argos: the chat never leaves this Mac",
                )}
                className="shrink-0 rounded-full bg-inset px-2 py-px text-[11px] font-medium text-text-2"
              >
                MLX
              </span>
            )}
            {isCurrent(m) && (
              <span className="shrink-0 text-ink">
                <CheckIcon size={15} />
              </span>
            )}
          </button>
        ))}
        {models.data && shown.length === 0 && (
          <p className="m-0 px-3 py-2 text-[12.5px] text-meta">
            {tr("맞는 모델이 없어요", "No matching models")}
          </p>
        )}
        {models.data?.errors.map((e) => (
          <p key={e} className="m-0 px-3 py-1 text-[11.5px] text-meta">
            {e}
          </p>
        ))}
      </div>
      {data?.effort_supported && (
        <div className="flex items-center gap-1 border-t border-line-soft px-3 py-2">
          <span className="grow text-[12.5px] text-text-3">
            {tr("추론 수준", "Reasoning")}
          </span>
          {EFFORTS.map((e) => (
            <button
              key={e.value}
              type="button"
              aria-pressed={data?.effort === e.value}
              onClick={() =>
                save.mutate({
                  effort: data?.effort === e.value ? null : e.value,
                })
              }
              className="h-7 cursor-pointer rounded-full border border-transparent px-2.5 text-[12.5px] text-text-3 hover:text-ink aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:font-medium aria-pressed:text-on-dark"
            >
              {e.label}
            </button>
          ))}
        </div>
      )}
      {data?.problem ? (
        <p
          role="alert"
          className="m-0 border-t border-line-soft px-3 py-2 text-[12px] text-danger"
        >
          {data.problem}
        </p>
      ) : (
        data?.resolved_model && (
          <p className="m-0 border-t border-line-soft px-3 py-2 text-[12px] text-meta">
            {automatic ? `${tr("자동", "Automatic")} → ` : ""}
            {data.provider_name} · {data.resolved_model}
          </p>
        )
      )}
      {save.error && (
        <p role="alert" className="m-0 px-3 py-2 text-[12px] text-danger">
          {save.error.message}
        </p>
      )}
    </div>
  );
}

/** In place of the model picker when the message calls an agent: its own model. */
export function AgentBadge({ agent }: { agent: Agent }) {
  return (
    <span
      className={`${pill} flex min-w-0 items-center gap-1.5`}
      title={tr(
        "봇이 자기 모델로 답해요",
        "The bot answers with its own model",
      )}
    >
      <AgentAvatar id={agent.name} size={18} />
      <span className="truncate">@{agent.name}</span>
    </span>
  );
}
