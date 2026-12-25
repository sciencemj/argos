import {
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import {
  type Bot,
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
import { CheckIcon, ChevronDownIcon } from "./icons";
import { field, LocalityBadge, localityLabel, popover, VisionChip } from "./ui";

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
  /** Before a search only the first few show, so a long list hides no other group. */
  short?: boolean;
};

const FEW = 8;

/** A button that opens a searchable list of models in groups. The search field keeps the
 * focus: ↑↓ Enter Esc. */
function ModelMenu({
  label: name,
  text,
  title,
  value,
  groups,
  onChange,
  onOpen,
  pill = false,
}: {
  label: string;
  text: ReactNode;
  title?: string;
  value: string;
  groups: Group[];
  onChange: (value: string) => void;
  onOpen?: () => void;
  /** The composer's chip: the list opens above the whole (positioned) composer. */
  pill?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState<number>();
  const listId = useId();
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  const typed = query.trim();
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = groups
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
      if (typed || !group.short || items.length <= FEW + 1)
        return { ...group, items };
      const few = items.filter((item, i) => i < FEW || item.value === value);
      const more = items.length - few.length;
      const note = t(
        `검색하면 ${more}개가 더 나와요.`,
        `Search to see ${more} more.`,
      );
      return { ...group, items: few, note };
    })
    .filter((group) => group.items.length > 0 || (!typed && group.note));
  const flat = shown.flatMap((group) => group.items);
  // Until the keys or the pointer move it: the chosen one, else the first.
  const start = typed ? 0 : flat.findIndex((item) => item.value === value);
  const at = Math.min(active ?? Math.max(0, start), flat.length - 1);

  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    // A dialog scrolls to show the whole list.
    if (!pill) menu.current?.scrollIntoView?.({ block: "nearest" });
    return () => document.removeEventListener("mousedown", away);
  }, [open, pill]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: follows the active row
  useEffect(() => {
    list.current
      ?.querySelector("[data-active]")
      ?.scrollIntoView?.({ block: "nearest" });
  }, [at, open]);

  const show = () => {
    onOpen?.();
    setQuery("");
    setActive(undefined);
    setOpen(true);
  };
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  const choose = (item?: Item) => {
    if (!item) return;
    close();
    if (item.value !== value) onChange(item.value);
  };
  const onKey = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown") setActive(Math.min(flat.length - 1, at + 1));
    else if (event.key === "ArrowUp") setActive(Math.max(0, at - 1));
    else if (event.key === "Enter") choose(flat[at]);
    else if (event.key === "Escape") close();
    else if (event.key === "Tab") {
      setOpen(false);
      return;
    } else return;
    event.preventDefault();
    event.stopPropagation();
  };

  let index = -1;
  return (
    <div ref={root} className={pill ? "" : "relative"}>
      <button
        ref={button}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={name}
        title={title}
        onClick={() => (open ? close() : show())}
        className={`${
          pill
            ? "h-8 rounded-lg px-2 text-[12px] text-text-2 transition-colors hover:bg-inset hover:text-ink"
            : field
        } flex max-w-full cursor-pointer items-center justify-between gap-2 text-left`}
      >
        <span className="truncate">{text}</span>
        <span
          className={`text-text-3 transition-transform duration-150 ${open ? "rotate-180" : ""}`}
        >
          <ChevronDownIcon />
        </span>
      </button>
      {open && (
        <div
          ref={menu}
          className={`${popover} menu-motion absolute z-30 flex max-h-[min(360px,60vh)] flex-col overflow-hidden ${
            pill
              ? "bottom-full left-2 mb-1 w-[min(360px,calc(100%-16px))] origin-bottom-left"
              : "top-full left-0 mt-1 w-full min-w-[240px] origin-top-left"
          }`}
        >
          <input
            // biome-ignore lint/a11y/noAutofocus: the list was just opened to pick from
            autoFocus
            role="combobox"
            aria-label={t(`${name} 검색`, `Search models: ${name}`)}
            aria-expanded="true"
            aria-controls={listId}
            aria-activedescendant={flat[at] ? `${listId}-${at}` : undefined}
            className="h-10 w-full shrink-0 border-0 border-b border-line-soft bg-transparent px-4 text-[13.5px] text-text outline-none placeholder:text-meta focus-visible:outline-none"
            placeholder={t("모델 검색", "Search models")}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(undefined);
            }}
            onKeyDown={onKey}
          />
          <div
            ref={list}
            id={listId}
            role="listbox"
            aria-label={name}
            className="flex min-h-0 flex-col gap-0.5 overflow-y-auto p-1.5"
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
                      onClick={() => choose(item)}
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
      )}
    </div>
  );
}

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

/** The composer's model: automatic (or the bot's own), or any model of any connection. */
export function ChatModelMenu({
  space,
  providers,
  bot,
  chosen,
}: {
  space: Space;
  providers: Provider[];
  bot?: Bot;
  chosen: ReturnType<typeof useChatModel>;
}) {
  const [asked, setAsked] = useState(false);
  const enabled = providers.filter((p) => p.enabled);
  // A private space does not even ask the cloud what it has.
  const barred = (locality: string) => space.private && locality === "cloud";
  const lists = useProviderLists(
    enabled.map((p) => p.id),
    (id) => asked && !barred(enabled.find((p) => p.id === id)?.locality ?? ""),
  );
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
      short: true,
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

  const { pin, provider, model } = chosen;
  return (
    <ModelMenu
      pill
      label={t("모델", "Model")}
      title={
        pin
          ? `${provider?.name} · ${pin.model_id}`
          : `${auto.label}: ${auto.hint}`
      }
      text={pin ? (model?.label ?? pin.model_id) : auto.label}
      value={pin ? join(pin.provider_id, pin.model_id) : AUTO}
      groups={[
        { id: "auto", items: [{ value: AUTO, ...auto }] },
        ...enabled.map(groupOf),
      ]}
      onChange={(value) => chosen.pick(split(value))}
      onOpen={() => setAsked(true)}
    />
  );
}
