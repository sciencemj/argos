import { type FormEvent, useState } from "react";
import {
  type Connector,
  type ConnectorPatch,
  useCalendarConflicts,
  useConnectors,
  useResolveConflict,
  useSaveConnector,
  useSpaces,
  useSyncConnector,
} from "../../api";
import { t } from "../../i18n";
import {
  btn,
  Chip,
  card,
  ErrorText,
  field,
  formatTime,
  label,
  SectionTitle,
  SelectMenu,
} from "../../ui";

type Settings = Record<string, unknown>;

const SECRET: Record<Connector["key"], { name: string; hint: string }> = {
  caldav: {
    name: t("앱 전용 암호", "App-specific password"),
    hint: t(
      "appleid.apple.com → 로그인 및 보안 → 앱 전용 암호에서 만들어요.",
      "Create one at appleid.apple.com → Sign-In and Security → App-Specific Passwords.",
    ),
  },
  canvas: {
    name: t("액세스 토큰", "Access token"),
    hint: t(
      "Canvas 계정 → 설정 → 새 액세스 토큰. 읽기(GET)만 하고 다른 주소로는 보내지 않아요.",
      "Canvas Account → Settings → New Access Token. Argos only reads (GET) and never sends the token to another address.",
    ),
  },
  github: {
    name: t("개인 액세스 토큰", "Personal access token"),
    hint: t(
      "읽기 전용 토큰이면 충분해요 (Issues·Pull requests·Notifications 읽기).",
      "A read-only token is enough (read access to Issues, Pull requests and Notifications).",
    ),
  },
};

const DESCRIPTION: Record<Connector["key"], string> = {
  caldav: t(
    "iCloud 캘린더와 일정을 주고받아요. Argos는 'Argos' 캘린더(스페이스별로 나누면 'Argos · 스페이스')에만 써요.",
    "Syncs events with iCloud Calendar both ways. Argos only writes to the “Argos” calendar (or “Argos · Space” calendars if you split them by space).",
  ),
  canvas: t(
    "과목의 과제는 할 일로, 최근 공지는 스페이스 메시지로 가져와요. 과목마다 스페이스를 골라 주세요.",
    "Brings in course assignments as tasks and recent announcements as space messages. Choose a space for each course.",
  ),
  github: t(
    "나에게 맡겨진 이슈·리뷰 요청은 할 일로, 알림은 메시지로 한 스페이스에 가져와요.",
    "Brings your assigned issues and review requests in as tasks and your notifications as messages, all in one space.",
  ),
};

const STATE: Record<string, string> = {
  never: t("아직 동기화하지 않았어요", "Not synced yet"),
  syncing: t("동기화하는 중…", "Syncing…"),
  ok: t("동기화됨", "Synced"),
  error: t("오류", "Error"),
  idle: t("멈춤", "Stopped"),
};

const COUNT: Record<string, string> = {
  created: t("새로", "New"),
  updated: t("바뀜", "Updated"),
  pushed: t("올림", "Sent"),
  deleted: t("지움", "Deleted"),
  conflicts: t("충돌", "Conflicts"),
  kept: t("지우지 않고 둠", "Kept here"),
  returned: t("캘린더에 둠", "Left in calendar"),
  courses: t("과목", "Courses"),
  notices: t("공지·알림", "Notices"),
  closed: t("닫힘", "Closed"),
  reopened: t("다시 열림", "Reopened"),
};

const text = (settings: Settings, key: string) =>
  typeof settings[key] === "string" ? (settings[key] as string) : "";
const flag = (settings: Settings, key: string) => settings[key] !== false;
const map = (settings: Settings, key: string) =>
  (settings[key] ?? {}) as Record<string, string>;

function Check({
  checked,
  onChange,
  children,
  disabled,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  children: string;
  disabled?: boolean;
}) {
  return (
    <label className="flex items-center gap-2 text-[13.5px] text-text-2">
      <input
        type="checkbox"
        className="size-4 shrink-0 accent-[var(--cta)]"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
      {children}
    </label>
  );
}

/** One space per row: a connected calendar or course goes into the chosen space. */
function SpaceMap({
  rows,
  value,
  onChange,
  disabled,
}: {
  rows: { id: string; name: string }[];
  value: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
  disabled: boolean;
}) {
  const { data: spaces = [] } = useSpaces();
  const options = [
    { value: "", label: t("가져오지 않음", "Don't import") },
    ...spaces
      .filter((s) => s.kind !== "system")
      .map((s) => ({ value: s.id, label: s.name })),
  ];
  return (
    <ul className="m-0 flex list-none flex-col p-0">
      {rows.map((row) => (
        <li
          key={row.id}
          className="grid grid-cols-[minmax(0,1fr)_minmax(0,200px)] items-center gap-3 border-b border-line-soft py-1.5 last:border-b-0"
        >
          <span className="truncate text-[13.5px] text-text-2">{row.name}</span>
          <SelectMenu
            label={t(`${row.name} 스페이스`, `Space for ${row.name}`)}
            value={value[row.id] ?? ""}
            disabled={disabled}
            options={options}
            onChange={(space) => {
              const next = { ...value };
              if (space) next[row.id] = space;
              else delete next[row.id];
              onChange(next);
            }}
          />
        </li>
      ))}
    </ul>
  );
}

function Conflicts() {
  const { data: conflicts = [] } = useCalendarConflicts(true);
  const resolve = useResolveConflict();
  const left = resolve.data?.kept ?? 0;
  if (conflicts.length === 0 && left === 0) return null;
  const gone = conflicts.filter((c) => c.gone);
  // Exactly the rows on screen, as they are on screen.
  const choose = (keep: "app" | "calendar", rows: typeof conflicts) =>
    resolve.mutate({
      keep,
      rows: rows.map(({ id, version }) => ({ id, version })),
    });
  return (
    <div className="flex flex-col gap-1">
      <span className={label}>
        {t("골라야 할 일정", "Events to decide on")}
      </span>
      {gone.length > 0 && (
        <p className="m-0 flex flex-wrap items-center gap-2 text-[12px] text-meta">
          <span className={`min-w-0 flex-1 ${t("", "max-md:min-w-full")}`}>
            {t(
              `${gone.length}개는 캘린더에서 사라졌어요. 한꺼번에 사라졌거나, 캘린더가 보이지 않거나, Argos에서 고친 내용이 있어 지우지 않고 남겨 뒀어요. 캘린더에 다시 보이면 저절로 정리돼요.`,
              `${gone.length} ${gone.length === 1 ? "event is" : "events are"} gone from the calendar but kept here. Argos keeps events when many disappear at once, when their calendar isn't available, or when you edited them in Argos. If ${gone.length === 1 ? "it shows" : "they show"} up in the calendar again, this notice goes away.`,
            )}
          </span>
          {gone.length > 1 && (
            <>
              <button
                type="button"
                className={btn.ghost}
                disabled={resolve.isPending}
                onClick={() => choose("app", gone)}
              >
                {t("모두 남기기", "Keep all")}
              </button>
              <button
                type="button"
                className={btn.ghost}
                disabled={resolve.isPending}
                onClick={() => choose("calendar", gone)}
              >
                {t("모두 지우기", "Delete all")}
              </button>
            </>
          )}
        </p>
      )}
      <ul className="m-0 flex list-none flex-col p-0">
        {conflicts.map((c) => (
          <li
            key={c.id}
            className="flex flex-wrap items-center gap-2 border-b border-line-soft py-2 last:border-b-0"
          >
            <span
              className={`min-w-0 flex-1 text-[13.5px] text-text-2 ${t("", "max-md:min-w-full")}`}
            >
              {c.gone
                ? t(
                    `${c.app_title} · 캘린더(${c.calendar})에서 사라짐`,
                    `${c.app_title} · Gone from the calendar (${c.calendar})`,
                  )
                : t(
                    `앱: ${c.app_title} · 캘린더(${c.calendar}): ${c.calendar_title}`,
                    `App: ${c.app_title} · Calendar (${c.calendar}): ${c.calendar_title}`,
                  )}
            </span>
            <button
              type="button"
              className={btn.ghost}
              disabled={resolve.isPending}
              onClick={() => choose("app", [c])}
            >
              {c.gone
                ? t("남기기", "Keep")
                : c.read_only
                  ? t("앱 쪽을 새 일정으로", "Add app version as new")
                  : t("앱 쪽 남기기", "Keep app version")}
            </button>
            <button
              type="button"
              className={btn.ghost}
              disabled={resolve.isPending}
              onClick={() => choose("calendar", [c])}
            >
              {c.gone
                ? t("지우기", "Delete")
                : t("캘린더 쪽 남기기", "Keep calendar version")}
            </button>
          </li>
        ))}
      </ul>
      {left > 0 && (
        <p role="status" className="m-0 text-[12px] text-meta">
          {t(
            `${left}개는 그대로 뒀어요. 그사이 내용이 바뀌었거나, 캘린더에 다시 있거나, 캘린더가 답하지 않았어요. 다음 동기화 뒤에 다시 확인해 주세요.`,
            `Left ${left} ${left === 1 ? "event" : "events"} as is. Something changed in the meantime, the calendar has ${left === 1 ? "it" : "them"} again, or it didn't answer. Check again after the next sync.`,
          )}
        </p>
      )}
      <ErrorText error={resolve.error} />
    </div>
  );
}

/** The text settings each connector needs, saved with the secret in one form. */
const FIELDS: Record<
  Connector["key"],
  { key: string; name: string; placeholder: string }[]
> = {
  caldav: [
    {
      key: "username",
      name: t("Apple 계정", "Apple Account"),
      placeholder: "name@example.com",
    },
    {
      key: "calendar_name",
      name: t("Argos 캘린더 이름", "Argos calendar name"),
      placeholder: "Argos",
    },
  ],
  canvas: [
    {
      key: "url",
      name: t("LMS 주소", "LMS address"),
      placeholder: "https://canvas.example.edu",
    },
  ],
  github: [
    {
      key: "api_url",
      name: t("API 주소", "API address"),
      placeholder: "https://api.github.com",
    },
  ],
};

function ConnectorCard({ connector }: { connector: Connector }) {
  const save = useSaveConnector();
  const sync = useSyncConnector();
  const { data: spaces = [] } = useSpaces();
  const { key, settings, status } = connector;
  const fields = FIELDS[key];
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [secret, setSecret] = useState("");
  const busy = save.isPending;
  const patch = (body: ConnectorPatch) => save.mutate({ key, patch: body });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const changed = Object.fromEntries(
      Object.entries(draft).filter(([k, v]) => v !== text(settings, k)),
    );
    const body: ConnectorPatch = {};
    if (Object.keys(changed).length) body.settings = changed;
    if (secret.trim()) body.secret = secret;
    if (!body.settings && !body.secret) return;
    save.mutate(
      { key, patch: body },
      {
        onSuccess: () => {
          setDraft({});
          setSecret("");
        },
      },
    );
  };

  const counts = Object.entries(status.counts ?? {})
    .filter(([, n]) => n > 0)
    .map(([k, n]) => `${COUNT[k] ?? k}${t(" ", ": ")}${n}`)
    .join(" · ");
  const state = status.state ?? "never";
  const id = `connector-${key}`;
  const otherCalendars = (status.calendars ?? []).filter((c) => !c.writable);

  return (
    <li className="flex flex-col gap-3 border-b border-line-soft py-4 first:pt-0 last:border-b-0 last:pb-0">
      <SectionTitle
        id={id}
        as="h3"
        title={connector.label}
        note={status.account && <Chip>{status.account}</Chip>}
        action={
          <>
            <button
              type="button"
              className={btn.outline}
              disabled={!connector.enabled || connector.running}
              onClick={() => sync.mutate(key)}
            >
              {connector.running
                ? t("동기화 중…", "Syncing…")
                : t("지금 동기화", "Sync now")}
            </button>
            <Check
              checked={connector.enabled}
              disabled={busy}
              onChange={(enabled) => patch({ enabled })}
            >
              {t("켜기", "On")}
            </Check>
          </>
        }
        hint={DESCRIPTION[key]}
      />
      <p
        className={`m-0 text-[12px] ${state === "error" ? "text-danger" : "text-text-2"}`}
        aria-live="polite"
      >
        {STATE[state] ?? state}
        {state === "error" && status.last_error ? `: ${status.last_error}` : ""}
        {status.last_sync_at
          ? t(
              ` · 마지막 성공 ${formatTime(status.last_sync_at)}`,
              ` · Last success: ${formatTime(status.last_sync_at)}`,
            )
          : ""}
        {counts ? ` · ${counts}` : ""}
      </p>

      <form
        className="grid grid-cols-2 gap-x-4 gap-y-3 max-md:grid-cols-1"
        onSubmit={submit}
        aria-labelledby={id}
      >
        {fields.map((f) => (
          <label key={f.key} className="flex flex-col gap-1">
            <span className={label}>{f.name}</span>
            <input
              className={field}
              value={draft[f.key] ?? text(settings, f.key)}
              placeholder={f.placeholder}
              autoComplete="off"
              onChange={(event) =>
                setDraft({ ...draft, [f.key]: event.target.value })
              }
            />
          </label>
        ))}
        <label className="flex flex-col gap-1">
          <span className={label}>
            {SECRET[key].name}
            {connector.has_secret ? t(" (저장됨)", " (saved)") : ""}
          </span>
          <input
            className={field}
            type="password"
            value={secret}
            placeholder={
              connector.has_secret
                ? t("바꿀 때만 적어 주세요", "Fill in only to change it")
                : ""
            }
            autoComplete="new-password"
            onChange={(event) => setSecret(event.target.value)}
          />
        </label>
        <div className="col-span-full flex flex-wrap items-center gap-2">
          <span className="min-w-0 flex-1 text-[12px] text-meta">
            {SECRET[key].hint}{" "}
            {t("키체인에 저장해요.", "It's stored in the keychain.")}
          </span>
          <button type="submit" className={btn.outline} disabled={busy}>
            {t("저장", "Save")}
          </button>
        </div>
      </form>

      {key === "caldav" && (
        <>
          <div className="flex flex-wrap gap-x-5 gap-y-2">
            <Check
              checked={flag(settings, "split_spaces")}
              disabled={busy}
              onChange={(v) => patch({ settings: { split_spaces: v } })}
            >
              {t("스페이스별 캘린더로 나누기", "Use a calendar per space")}
            </Check>
            <Check
              checked={flag(settings, "push_tasks")}
              disabled={busy}
              onChange={(v) => patch({ settings: { push_tasks: v } })}
            >
              {t(
                "할 일 마감도 캘린더에 올리기",
                "Add task deadlines to the calendar",
              )}
            </Check>
          </div>
          {otherCalendars.length > 0 && (
            <div className="flex flex-col gap-1">
              <span className={label}>
                {t("가져올 캘린더 (읽기만)", "Calendars to import (read only)")}
              </span>
              <SpaceMap
                rows={otherCalendars.map((c) => ({ id: c.url, name: c.name }))}
                value={map(settings, "calendar_spaces")}
                disabled={busy}
                onChange={(next) =>
                  patch({ settings: { calendar_spaces: next } })
                }
              />
            </div>
          )}
          {(status.conflicts ?? 0) > 0 && <Conflicts />}
        </>
      )}

      {key === "canvas" && (status.courses ?? []).length > 0 && (
        <div className="flex flex-col gap-1">
          <span className={label}>
            {t("과목 → 스페이스", "Course → Space")}
          </span>
          <SpaceMap
            rows={status.courses ?? []}
            value={map(settings, "course_spaces")}
            disabled={busy}
            onChange={(next) => patch({ settings: { course_spaces: next } })}
          />
        </div>
      )}

      {key === "github" && (
        <>
          <div className="flex max-w-[320px] flex-col gap-1">
            <span className={label}>
              {t("가져올 스페이스", "Space to import into")}
            </span>
            <SelectMenu
              label={t("GitHub 스페이스", "Space for GitHub")}
              value={text(settings, "space_id") || undefined}
              disabled={busy}
              options={spaces
                .filter((s) => s.kind !== "system")
                .map((s) => ({ value: s.id, label: s.name }))}
              onChange={(space_id) => patch({ settings: { space_id } })}
            />
          </div>
          <div className="flex flex-wrap gap-x-5 gap-y-2">
            <Check
              checked={flag(settings, "issues")}
              disabled={busy}
              onChange={(v) => patch({ settings: { issues: v } })}
            >
              {t("맡은 이슈", "Assigned issues")}
            </Check>
            <Check
              checked={flag(settings, "reviews")}
              disabled={busy}
              onChange={(v) => patch({ settings: { reviews: v } })}
            >
              {t("리뷰 요청", "Review requests")}
            </Check>
            <Check
              checked={flag(settings, "notifications")}
              disabled={busy}
              onChange={(v) => patch({ settings: { notifications: v } })}
            >
              {t("알림", "Notifications")}
            </Check>
          </div>
        </>
      )}
      <ErrorText error={save.error ?? sync.error} />
    </li>
  );
}

/** External connections: each one is off until its secret and settings are in. */
export function ConnectorsSection() {
  const { data: connectors = [] } = useConnectors();
  return (
    <section
      className={`${card} flex flex-col gap-3 p-5`}
      aria-labelledby="connectors"
    >
      <SectionTitle id="connectors" title={t("외부 연결", "Connectors")} />
      <ul className="m-0 flex list-none flex-col p-0">
        {connectors.map((c) => (
          <ConnectorCard key={c.key} connector={c} />
        ))}
      </ul>
    </section>
  );
}
