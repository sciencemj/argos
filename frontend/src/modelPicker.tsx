import {
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import {
  type Bot,
  type Effort,
  errorText,
  type Pin,
  type Provider,
  type ProviderModel,
  type ProviderModels,
  type Space,
  useProviderLists,
  useProviderModels,
} from "./api";
import { t } from "./i18n";
import {
  BoltIcon,
  BoxIcon,
  CheckIcon,
  ChevronDownIcon,
  ChipIcon,
  CloudIcon,
  CodeIcon,
  DoubleBoltIcon,
  KeyIcon,
  LayersIcon,
  SearchIcon,
  TerminalIcon,
} from "./icons";
import { useTurboOf } from "./turbo";
import {
  BotDot,
  botColor,
  ErrorText,
  field,
  LocalityBadge,
  localityLabel,
  popover,
  segment,
  VisionChip,
} from "./ui";

type Item = { value: string; label: string; hint?: string; vision?: boolean };
type Group = {
  id: string;
  title?: string;
  locality?: string;
  /** Said under the group: still loading, or why the list is short. */
  note?: string;
  items: Item[];
  /** Other names work too: the typed one becomes this value. */
  custom?: (name: string) => string;
};

/** Closes what is open in `root` when something outside is pressed. */
function useAway(
  root: RefObject<HTMLElement | null>,
  open: boolean,
  close: () => void,
) {
  const latest = useRef(close);
  latest.current = close;
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) latest.current();
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open, root]);
}

/** A search field over a list of models in groups. The field keeps the focus: ↑↓ Enter.
 * `children` stands between the two; `beside` at the left of the list. */
function ModelSearch({
  label: name,
  placeholder,
  value,
  groupsFor,
  onChoose,
  children,
  beside,
}: {
  label: string;
  placeholder: string;
  value: string;
  /** What there is to search with these words, or all to show without any. */
  groupsFor: (searching: boolean) => Group[];
  onChoose: (value: string) => void;
  children?: ReactNode;
  beside?: ReactNode;
}) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState<number>();
  const listId = useId();
  const list = useRef<HTMLDivElement>(null);

  const typed = query.trim();
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = groupsFor(typed !== "")
    .map((group) => {
      const items = group.items.filter((item) => {
        const text = `${group.title ?? ""} ${item.label} ${item.value}`;
        return words.every((word) => text.toLowerCase().includes(word));
      });
      if (typed && group.custom && !group.items.some((i) => i.label === typed))
        items.push({
          value: group.custom(typed),
          label: t(`“${typed}” 직접 쓰기`, `Use “${typed}”`),
        });
      return { ...group, items };
    })
    .filter((group) => group.items.length > 0 || (!typed && group.note));
  const flat = shown.flatMap((group) => group.items);
  // Until the keys or the pointer move it: the chosen one, else the first.
  const start = typed ? 0 : flat.findIndex((item) => item.value === value);
  const at = Math.min(active ?? Math.max(0, start), flat.length - 1);

  // biome-ignore lint/correctness/useExhaustiveDependencies: follows the active row
  useEffect(() => {
    list.current
      ?.querySelector("[data-active]")
      ?.scrollIntoView?.({ block: "nearest" });
  }, [at]);

  const onKey = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown") setActive(Math.min(flat.length - 1, at + 1));
    else if (event.key === "ArrowUp") setActive(Math.max(0, at - 1));
    else if (event.key === "Enter") {
      if (flat[at]) onChoose(flat[at].value);
    } else return;
    event.preventDefault();
    event.stopPropagation();
  };

  let index = -1;
  return (
    <>
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-line-soft focus-within:border-step-3 px-4 text-text-3">
        <SearchIcon size={15} />
        <input
          // biome-ignore lint/a11y/noAutofocus: the list was just opened to pick from
          autoFocus
          role="combobox"
          aria-label={t(`${name} 검색`, `Search models: ${name}`)}
          aria-expanded="true"
          aria-controls={listId}
          aria-activedescendant={flat[at] ? `${listId}-${at}` : undefined}
          className="h-full min-w-0 flex-1 border-0 bg-transparent p-0 text-[13.5px] text-text outline-none placeholder:text-meta focus-visible:outline-none"
          placeholder={placeholder}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setActive(undefined);
          }}
          onKeyDown={onKey}
        />
      </div>
      {children}
      <div className="flex min-h-0 flex-1">
        {beside}
        <div
          ref={list}
          id={listId}
          role="listbox"
          aria-label={name}
          className="flex min-h-0 min-w-0 flex-1 flex-col gap-0.5 overflow-y-auto p-1.5"
        >
          {flat.length === 0 && typed && (
            <p className="m-0 px-2.5 py-2 text-[13.5px] text-meta">
              {t("맞는 모델이 없어요.", "No matching models.")}
            </p>
          )}
          {shown.map((group) => (
            // biome-ignore lint/a11y/useSemanticElements: a listbox groups with role=group
            <div
              key={group.id}
              role="group"
              aria-label={group.title}
              className="flex flex-col gap-0.5"
            >
              {group.title && (
                <div className="flex items-center gap-2 px-2.5 pt-2.5 pb-1">
                  <span className="min-w-0 truncate text-[12px] text-meta">
                    {group.title}
                  </span>
                  {group.locality && (
                    <LocalityBadge locality={group.locality} />
                  )}
                </div>
              )}
              {group.items.map((item) => {
                index += 1;
                const mine = index;
                const selected = item.value === value;
                return (
                  // Keys go to the search field (aria-activedescendant).
                  // biome-ignore lint/a11y/useKeyWithClickEvents: see above
                  <div
                    key={item.value}
                    id={`${listId}-${mine}`}
                    role="option"
                    tabIndex={-1}
                    aria-selected={selected}
                    data-active={mine === at ? "" : undefined}
                    onMouseMove={() => setActive(mine)}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => onChoose(item.value)}
                    className={`flex cursor-pointer items-center gap-2 rounded-xl px-2.5 py-1.5 ${mine === at ? "bg-inset" : ""}`}
                  >
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span
                        className={`text-[13.5px] wrap-anywhere ${selected ? "font-medium text-ink" : "text-text"}`}
                      >
                        {item.label}
                      </span>
                      {item.hint && (
                        <span className="text-[12px] text-meta">
                          {item.hint}
                        </span>
                      )}
                    </span>
                    {item.vision && <VisionChip />}
                    {selected && (
                      <span className="text-ink">
                        <CheckIcon size={15} />
                      </span>
                    )}
                  </div>
                );
              })}
              {group.note && !typed && (
                <p className="m-0 px-2.5 py-1 text-[12px] break-keep text-meta">
                  {group.note}
                </p>
              )}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

/** A field that opens a searchable list of models in groups. */
function ModelMenu({
  label: name,
  text,
  value,
  groups,
  onChange,
}: {
  label: string;
  text: ReactNode;
  value: string;
  groups: Group[];
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  useAway(root, open, () => setOpen(false));
  // A dialog scrolls to show the whole list.
  useEffect(() => {
    if (open) menu.current?.scrollIntoView?.({ block: "nearest" });
  }, [open]);
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  return (
    <div ref={root} className="relative">
      <button
        ref={button}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={name}
        onClick={() => (open ? close() : setOpen(true))}
        className={`${field} flex max-w-full cursor-pointer items-center justify-between gap-2 text-left`}
      >
        <span className="truncate">{text}</span>
        <Chevron open={open} />
      </button>
      {open && (
        // biome-ignore lint/a11y/noStaticElementInteractions: keys of the field inside
        <div
          ref={menu}
          onKeyDown={(event) => {
            if (event.key === "Tab") setOpen(false);
            if (event.key !== "Escape" || event.nativeEvent.isComposing) return;
            event.preventDefault();
            event.stopPropagation();
            close();
          }}
          className={`${popover} menu-motion absolute top-full left-0 z-30 mt-1 flex max-h-[min(360px,60vh)] w-full min-w-[240px] origin-top-left flex-col overflow-hidden`}
        >
          <ModelSearch
            label={name}
            placeholder={t("모델 검색", "Search models")}
            value={value}
            groupsFor={() => groups}
            onChoose={(next) => {
              close();
              if (next !== value) onChange(next);
            }}
          />
        </div>
      )}
    </div>
  );
}

const Chevron = ({ open }: { open: boolean }) => (
  <span
    className={`shrink-0 text-text-3 transition-transform duration-150 ${open ? "rotate-180" : ""}`}
  >
    <ChevronDownIcon />
  </span>
);

const LOADING = t("모델을 불러오는 중…", "Loading models…");

/** One connection's model, from its list or typed. "" is `top` (when there is one). */
export function ModelField({
  label,
  value,
  onChange,
  list,
  loading = false,
  top,
  placeholder = t("모델 고르기", "Choose a model"),
}: {
  label: string;
  value: string;
  onChange: (model: string) => void;
  list?: ProviderModels;
  loading?: boolean;
  top?: string;
  placeholder?: string;
}) {
  const models = list?.models ?? [];
  const known = models.find((m) => m.id === value);
  const items = models.map((m) => ({
    value: m.id,
    label: m.label,
    hint: m.label === m.id ? undefined : m.id,
  }));
  if (value && !known) items.unshift({ value, label: value, hint: undefined });
  const note = loading
    ? LOADING
    : list?.error
      ? errorText(422, { code: list.error })
      : items.length === 0
        ? t(
            "목록이 없으면 위에 모델 이름을 적어 주세요.",
            "If there's no list, type the model name above.",
          )
        : undefined;
  return (
    <ModelMenu
      label={label}
      value={value}
      text={
        value ? (
          (known?.label ?? value)
        ) : (
          <span className={top ? "" : "text-meta"}>{top ?? placeholder}</span>
        )
      }
      groups={[
        ...(top ? [{ id: "top", items: [{ value: "", label: top }] }] : []),
        { id: "models", items, note, custom: (name: string) => name },
      ]}
      onChange={onChange}
    />
  );
}

/** `ModelField` for a saved connection: asks it for its models. */
export function ProviderModelField({
  providerId,
  ...props
}: { providerId: string } & Omit<
  Parameters<typeof ModelField>[0],
  "list" | "loading"
>) {
  const { data, isLoading } = useProviderModels(providerId);
  return <ModelField {...props} list={data} loading={isLoading} />;
}

// The chat's choice ------------------------------------------------------------------------

const key = (spaceId: string) => `argos.model.${spaceId}`;

function readPin(spaceId: string): Pin | undefined {
  try {
    const pin = JSON.parse(localStorage.getItem(key(spaceId)) ?? "null");
    return pin?.provider_id && pin?.model_id ? pin : undefined;
  } catch {
    return undefined;
  }
}

/** The model picked in the composer, remembered per space on this device. It counts only
 * while it can run: its connection is on, still has the model, and a private space keeps
 * off the cloud. Otherwise the choice is automatic again. */
export function useChatModel(space: Space, providers: Provider[]) {
  // Kept here too, for when the browser refuses storage.
  const [saved, setSaved] = useState(() => ({
    space: space.id,
    pin: readPin(space.id),
  }));
  const pin = saved.space === space.id ? saved.pin : readPin(space.id);
  const provider = providers.find((p) => p.id === pin?.provider_id);
  const { data: list } = useProviderModels(
    provider?.enabled ? provider.id : undefined,
  );
  const model = list?.models.find((m) => m.id === pin?.model_id);
  const gone = list?.complete && !model;
  const locality = model?.locality ?? provider?.locality;
  const usable =
    pin &&
    provider?.enabled &&
    !gone &&
    !(space.private && locality === "cloud");
  const pick = (next?: Pin) => {
    setSaved({ space: space.id, pin: next });
    try {
      if (next) localStorage.setItem(key(space.id), JSON.stringify(next));
      else localStorage.removeItem(key(space.id));
    } catch {
      // private mode: the choice lasts this visit only
    }
  };
  return {
    pin: usable ? pin : undefined,
    provider: usable ? provider : undefined,
    model: usable ? model : undefined,
    pick,
  };
}

const AUTO = "";
// Connection ids are UUIDs, so the first slash ends them (model names have slashes).
const join = (provider: string, model: string) => `${provider}/${model}`;
const split = (value: string): Pin | undefined => {
  const at = value.indexOf("/");
  return at < 0
    ? undefined
    : { provider_id: value.slice(0, at), model_id: value.slice(at + 1) };
};

// Order and words of the thinking choice ("" keeps the connection's or the model's own).
export const EFFORT_LABEL: Record<Effort, string> = {
  off: t("생각 안 함", "No thinking"),
  on: t("생각함", "Thinking"),
  low: t("생각 낮게", "Low thinking"),
  medium: t("생각 보통", "Medium thinking"),
  high: t("생각 높게", "High thinking"),
  xhigh: t("생각 아주 높게", "Very high thinking"),
  max: t("생각 최대", "Max thinking"),
};
/** Beside a model's name: "보통" ("Medium"), but "생각 안 함" in full. */
const shortEffort = (effort: Effort) =>
  effort === "off"
    ? EFFORT_LABEL.off
    : EFFORT_LABEL[effort].replace(/^생각 | thinking$/, "");

/** Our own drawings: what kind of connection it is. */
const KIND_ICON: Record<Provider["kind"], ReactNode> = {
  mlx_local: <ChipIcon />,
  ollama: <BoxIcon />,
  openai: <KeyIcon />,
  anthropic: <CloudIcon />,
  claude_code: <TerminalIcon />,
  codex: <CodeIcon />,
  strata: <LayersIcon />,
};

/** Native radio buttons drawn as segments, so the arrow keys work. */
function Segments<T extends string>({
  label: name,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: ReactNode; disabled?: boolean; why?: string }[];
  onChange: (value: T) => void;
}) {
  const id = useId();
  return (
    <div role="radiogroup" aria-label={name} className="flex flex-wrap gap-1">
      {options.map((option) => (
        <label
          key={option.value}
          title={option.why}
          className={`${segment(option.value === value)} flex max-w-full items-center gap-1.5 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus has-disabled:cursor-default has-disabled:text-meta has-disabled:opacity-60`}
        >
          <input
            type="radio"
            className="sr-only"
            name={id}
            checked={option.value === value}
            disabled={option.disabled}
            onChange={() => onChange(option.value)}
          />
          {option.label}
        </label>
      ))}
    </div>
  );
}

// "Very high thinking" is longer than "생각 아주 높게"; a phone has no room, there it wraps.
const rowName = `shrink-0 text-[13px] font-medium text-text ${t("w-[88px]", "w-[88px] md:w-[120px]")}`;

/** How long it thinks, as steps on a line: press, drag or ← →. Without a chosen step the
 * line is empty, and the connection's or the model's own way counts. */
function EffortSteps({
  steps,
  value,
  usual,
  onChange,
}: {
  steps: Effort[];
  value?: Effort;
  /** What it does without a choice, if that is known. */
  usual?: Effort | null;
  onChange: (value: Effort | "") => void;
}) {
  const id = useId();
  const at = value ? steps.indexOf(value) : -1;
  const middle = `${((at + 0.5) / steps.length) * 100}%`;
  return (
    <div className="flex items-center gap-3">
      <span className={rowName}>
        {value ? EFFORT_LABEL[value] : t("생각 기본", "Default thinking")}
      </span>
      <div
        role="radiogroup"
        aria-label={t("생각", "Thinking")}
        className="relative flex h-6 max-w-[240px] min-w-0 flex-1 touch-none rounded-full bg-inset has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus"
      >
        {at >= 0 && (
          <span
            aria-hidden="true"
            className="absolute inset-y-0 left-0 rounded-l-full bg-step-2 transition-[width] duration-150 motion-reduce:transition-none"
            style={{ width: middle }}
          />
        )}
        {steps.map((step) => (
          <label
            key={step}
            title={EFFORT_LABEL[step]}
            className="relative flex flex-1 cursor-pointer items-center justify-center"
            // Dragged over with the button down. A finger would stay with the first one.
            onPointerDown={(event) =>
              event.currentTarget.releasePointerCapture?.(event.pointerId)
            }
            onPointerEnter={(event) => {
              if (event.buttons === 1) onChange(step);
            }}
          >
            <input
              type="radio"
              className="sr-only"
              name={id}
              aria-label={EFFORT_LABEL[step]}
              checked={step === value}
              onChange={() => onChange(step)}
            />
            <span
              aria-hidden="true"
              className="size-1.5 rounded-full bg-step-3"
            />
          </label>
        ))}
        {at >= 0 && (
          <span
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 size-7 -translate-1/2 rounded-full border-2 border-ink bg-card shadow-raised transition-[left] duration-150 motion-reduce:transition-none"
            style={{ left: middle }}
          />
        )}
      </div>
      <button
        type="button"
        aria-pressed={!value}
        title={t(
          "연결이나 모델에 정해 둔 대로",
          "As set for the connection or model",
        )}
        className={`h-7 shrink-0 cursor-pointer rounded-full border px-3 text-[12px] whitespace-nowrap transition-colors ${value ? "border-line text-text-2 hover:border-step-3 hover:text-ink" : "border-transparent bg-inset font-medium text-ink"}`}
        onClick={() => onChange("")}
      >
        {t("기본", "Default")}
        {usual && ` · ${shortEffort(usual)}`}
      </button>
    </div>
  );
}

/** Qwen4's turbo mode: the setting of the settings page, here too. */
function TurboRow({ turbo }: { turbo: ReturnType<typeof useTurboOf> }) {
  if (!turbo) return null;
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-3">
        <span className={rowName}>{t("터보 모드", "Turbo mode")}</span>
        <Segments
          label={t("Qwen4 터보 모드", "Qwen4 turbo mode")}
          value={turbo.value}
          options={[
            { value: "off", label: t("끄기", "Off") },
            { value: "on", label: t("켜기", "On") },
            {
              value: "extreme",
              label: t("최고 속도", "Fastest"),
              disabled: !!turbo.missing,
              why: turbo.missing && FASTEST,
            },
          ]}
          onChange={turbo.set}
        />
      </div>
      <p className="m-0 text-[12px] break-keep text-meta">
        {turbo.missing && `${FASTEST} `}
        {t("다음 답부터 적용돼요.", "Applies from the next answer.")}
      </p>
      <ErrorText error={turbo.error} />
    </div>
  );
}
const FASTEST = t(
  "최고 속도는 설정의 앱 안 모델에서 새 파일을 받으면 고를 수 있어요.",
  "To choose Fastest, download the new file under In-app MLX models in Settings.",
);

/** The composer's one button for who answers and how. Its panel: the bots, any model of any
 * connection or the automatic choice, how long it thinks, and Qwen4's turbo mode. */
export function ModelPicker({
  space,
  providers,
  bots,
  bot,
  onBot,
  chosen,
  efforts,
  effort,
  effortDefault,
  onEffort,
}: {
  space: Space;
  providers: Provider[];
  bots: Bot[];
  bot?: Bot;
  onBot: (id?: string) => void;
  chosen: ReturnType<typeof useChatModel>;
  /** The steps the chosen model takes. */
  efforts: Effort[];
  effort?: Effort;
  effortDefault?: Effort | null;
  onEffort: (effort: Effort | "") => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useAway(root, open, () => setOpen(false));
  const own = providers.find((p) => p.id === bot?.provider_id);
  const auto = own
    ? {
        label: t("봇 모델", "Bot's model"),
        hint: `${own.name} · ${bot?.model || own.model_id}`,
      }
    : {
        label: t("모델 자동", "Auto model"),
        hint: t(
          "라우터가 메시지마다 골라요",
          "The router picks one for each message",
        ),
      };
  const { pin, provider, model } = chosen;
  const name = pin ? (model?.label ?? pin.model_id) : auto.label;
  // What answers without a pick here: a bot's own model.
  const runs = pin?.model_id ?? (own && (bot?.model || own.model_id));
  const turbo = useTurboOf(
    (pin ? provider : own)?.kind === "mlx_local" ? runs : undefined,
  );
  const fast =
    turbo?.value === "on"
      ? t("터보 모드 켜짐", "Turbo mode on")
      : turbo?.value === "extreme" &&
        t("터보 모드: 최고 속도", "Turbo mode: Fastest");
  const how = effort && EFFORT_LABEL[effort];
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: watches what is inside it
    <div
      ref={root}
      className="min-w-0"
      onBlur={(event) => {
        const to = event.relatedTarget;
        if (to && !event.currentTarget.contains(to)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (!open || event.key !== "Escape" || event.nativeEvent.isComposing)
          return;
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        button.current?.focus();
      }}
    >
      <button
        ref={button}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`${t("모델", "Model")}: ${[name, how, fast].filter(Boolean).join(" · ")}`}
        title={[
          pin
            ? `${provider?.name} · ${pin.model_id}`
            : `${auto.label}: ${auto.hint}`,
          how,
          fast,
        ]
          .filter(Boolean)
          .join(" · ")}
        onClick={() => setOpen(!open)}
        className="flex h-8 max-w-full cursor-pointer items-center gap-1.5 rounded-lg px-2 text-[13px] text-text transition-colors hover:bg-inset hover:text-ink"
      >
        <span className="truncate">{name}</span>
        {fast && (
          <span role="img" aria-label={fast} title={fast} className="shrink-0">
            {turbo?.value === "on" ? (
              <BoltIcon size={13} />
            ) : (
              <DoubleBoltIcon size={15} />
            )}
          </span>
        )}
        {effort && (
          <span className="shrink-0 text-meta">{shortEffort(effort)}</span>
        )}
        <Chevron open={open} />
      </button>
      {open && (
        <Panel
          space={space}
          providers={providers}
          bots={bots}
          bot={bot}
          onBot={onBot}
          auto={auto}
          own={own}
          chosen={chosen}
          efforts={efforts}
          effort={effort}
          effortDefault={effortDefault}
          onEffort={onEffort}
          routed={!pin && !bot?.provider_id}
          turbo={turbo}
        />
      )}
    </div>
  );
}

function Panel({
  space,
  providers,
  bots,
  bot,
  onBot,
  auto,
  own,
  chosen,
  efforts,
  effort,
  effortDefault,
  onEffort,
  routed,
  turbo,
}: Parameters<typeof ModelPicker>[0] & {
  auto: { label: string; hint: string };
  /** The router picks the model for each message. */
  routed: boolean;
  turbo: ReturnType<typeof useTurboOf>;
  /** The bot's own connection. */
  own?: Provider;
}) {
  const enabled = providers.filter((p) => p.enabled);
  // A private space does not even ask the cloud what it has.
  const barred = (locality: string) => space.private && locality === "cloud";
  const lists = useProviderLists(
    enabled.map((p) => p.id),
    (id) => !barred(enabled.find((p) => p.id === id)?.locality ?? ""),
  );
  const { pin } = chosen;
  const [connection, setConnection] = useState(
    () =>
      (
        chosen.provider ??
        enabled.find((p) => p.id === own?.id) ??
        enabled.find((p) => !barred(p.locality)) ??
        enabled[0]
      )?.id,
  );

  const groupOf = (provider: Provider, i: number): Group => {
    const head = {
      id: provider.id,
      title: provider.name,
      locality: provider.locality,
    };
    if (barred(provider.locality))
      return {
        ...head,
        items: [],
        note: t(
          "비공개 스페이스에서는 쓸 수 없어요.",
          "Not available in private spaces.",
        ),
      };
    const list = lists[i];
    const open = (list?.models ?? []).filter(
      (m: ProviderModel) => !barred(m.locality),
    );
    const items = open.map((m) => ({
      value: join(provider.id, m.id),
      label: m.label,
      vision: m.vision,
      hint:
        [
          m.id === provider.model_id && t("기본 모델", "Default model"),
          // Ollama can pass a model on to the cloud.
          m.locality !== provider.locality && localityLabel(m.locality),
        ]
          .filter(Boolean)
          .join(" · ") || undefined,
    }));
    return {
      ...head,
      items,
      note: !list
        ? LOADING
        : list.error
          ? errorText(422, { code: list.error })
          : items.length === 0
            ? t("고를 수 있는 모델이 없어요.", "No models to choose from.")
            : undefined,
      custom: list && !list.complete ? (n) => join(provider.id, n) : undefined,
    };
  };

  return (
    <div
      role="dialog"
      aria-label={t("답할 모델과 방식", "Model and how it answers")}
      className={`${popover} menu-motion absolute right-2 bottom-full z-30 mb-1 flex max-h-[min(480px,70dvh,calc(100dvh-var(--titlebar,0px)-124px))] [@media(height<480px)]:bottom-14 w-[min(460px,calc(100%-16px))] origin-bottom-right flex-col overflow-hidden`}
    >
      <ModelSearch
        label={t("모델", "Model")}
        placeholder={
          enabled.length > 1
            ? t("모든 연결에서 모델 검색", "Search models in all connections")
            : t("모델 검색", "Search models")
        }
        value={pin ? join(pin.provider_id, pin.model_id) : AUTO}
        groupsFor={(searching) => [
          { id: "auto", items: [{ value: AUTO, ...auto }] },
          ...enabled
            .map(groupOf)
            .filter((g) => searching || g.id === connection),
        ]}
        onChoose={(value) => chosen.pick(split(value))}
        beside={
          enabled.length > 1 && (
            <fieldset
              aria-label={t("연결", "Connections")}
              className="m-0 flex w-12 shrink-0 flex-col items-center gap-1 overflow-y-auto border-0 border-r border-line-soft p-0 py-1.5"
            >
              {enabled.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  aria-label={p.name}
                  aria-pressed={p.id === connection}
                  title={`${p.name} · ${localityLabel(p.locality)}`}
                  className={`flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-xl transition-colors ${p.id === connection ? "bg-inset text-ink" : "text-text-3 hover:text-ink"}`}
                  onClick={() => setConnection(p.id)}
                >
                  {KIND_ICON[p.kind]}
                </button>
              ))}
            </fieldset>
          )
        }
      >
        {bots.length > 0 && (
          <div className="flex max-h-[84px] shrink-0 items-start gap-2 overflow-y-auto border-b border-line-soft px-4 py-2">
            <span className="shrink-0 pt-1.5 text-[12px] text-meta">
              {t("답할 봇", "Answering bot")}
            </span>
            <Segments
              label={t("답할 봇", "Answering bot")}
              value={bot?.id ?? ""}
              options={[
                { value: "", label: "Argos" },
                ...bots.map((b) => ({
                  value: b.id,
                  why: `@${b.name}`,
                  label: (
                    <>
                      <BotDot color={botColor(bots, b.id)} />
                      <span className="truncate">{b.display_name}</span>
                    </>
                  ),
                })),
              ]}
              onChange={(id) => onBot(id || undefined)}
            />
          </div>
        )}
      </ModelSearch>
      {(efforts.length > 0 || turbo) && (
        <div className="flex shrink-0 flex-col gap-3 border-t border-line-soft px-4 py-3 empty:hidden">
          {efforts.length > 0 && (
            <div className="flex flex-col gap-1">
              <EffortSteps
                steps={efforts}
                value={effort}
                usual={effortDefault}
                onChange={onEffort}
              />
              {/* The router may pick a model that cannot take it: then it is skipped. */}
              {routed && effort && (
                <p className="m-0 text-[12px] text-meta">
                  {t(
                    "이 단계를 지원하는 모델에만 적용돼요.",
                    "Applies only to models that support this level.",
                  )}
                </p>
              )}
            </div>
          )}
          <TurboRow turbo={turbo} />
        </div>
      )}
    </div>
  );
}
