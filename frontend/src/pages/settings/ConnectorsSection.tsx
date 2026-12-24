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
import {
  btn,
  Chip,
  card,
  ErrorText,
  field,
  formatTime,
  label,
  SelectMenu,
} from "../../ui";

type Settings = Record<string, unknown>;

const SECRET: Record<Connector["key"], { name: string; hint: string }> = {
  caldav: {
    name: "앱 전용 암호",
    hint: "appleid.apple.com → 로그인 및 보안 → 앱 전용 암호에서 만들어요.",
  },
  canvas: {
    name: "액세스 토큰",
    hint: "Canvas 계정 → 설정 → 새 액세스 토큰. 읽기(GET)만 하고 다른 주소로는 보내지 않아요.",
  },
  github: {
    name: "개인 액세스 토큰",
    hint: "읽기 전용 토큰이면 충분해요 (Issues·Pull requests·Notifications 읽기).",
  },
};

const DESCRIPTION: Record<Connector["key"], string> = {
  caldav:
    "iCloud 캘린더와 일정을 주고받아요. Argos는 'Argos' 캘린더(스페이스별로 나누면 'Argos · 스페이스')에만 써요.",
  canvas:
    "과목의 과제는 할 일로, 최근 공지는 스페이스 메시지로 가져와요. 과목마다 스페이스를 골라 주세요.",
  github:
    "나에게 맡겨진 이슈·리뷰 요청은 할 일로, 알림은 메시지로 한 스페이스에 가져와요.",
};

const STATE: Record<string, string> = {
  never: "아직 동기화하지 않았어요",
  syncing: "동기화하는 중…",
  ok: "동기화됨",
  error: "오류",
  idle: "멈춤",
};

const COUNT: Record<string, string> = {
  created: "새로",
  updated: "바뀜",
  pushed: "올림",
  deleted: "지움",
  conflicts: "충돌",
  kept: "지우지 않고 둠",
  returned: "캘린더에 둠",
  courses: "과목",
  notices: "공지·알림",
  closed: "닫힘",
  reopened: "다시 열림",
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
    { value: "", label: "가져오지 않음" },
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
            label={`${row.name} 스페이스`}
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
      <span className={label}>골라야 할 일정</span>
      {gone.length > 0 && (
        <p className="m-0 flex flex-wrap items-center gap-2 text-[12px] text-meta">
          <span className="min-w-0 flex-1">
            {gone.length}개는 캘린더에서 사라졌어요. 한꺼번에 사라졌거나,
            캘린더가 보이지 않거나, Argos에서 고친 내용이 있어 지우지 않고 남겨
            뒀어요. 캘린더에 다시 보이면 저절로 정리돼요.
          </span>
          {gone.length > 1 && (
            <>
              <button
                type="button"
                className={btn.ghost}
                disabled={resolve.isPending}
                onClick={() => choose("app", gone)}
              >
                모두 남기기
              </button>
              <button
                type="button"
                className={btn.ghost}
                disabled={resolve.isPending}
                onClick={() => choose("calendar", gone)}
              >
                모두 지우기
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
            <span className="min-w-0 flex-1 text-[13.5px] text-text-2">
              {c.gone
                ? `${c.app_title} · 캘린더(${c.calendar})에서 사라짐`
                : `앱: ${c.app_title} · 캘린더(${c.calendar}): ${c.calendar_title}`}
            </span>
            <button
              type="button"
              className={btn.ghost}
              disabled={resolve.isPending}
              onClick={() => choose("app", [c])}
            >
              {c.gone
                ? "남기기"
                : c.read_only
                  ? "앱 쪽을 새 일정으로"
                  : "앱 쪽 남기기"}
            </button>
            <button
              type="button"
              className={btn.ghost}
              disabled={resolve.isPending}
              onClick={() => choose("calendar", [c])}
            >
              {c.gone ? "지우기" : "캘린더 쪽 남기기"}
            </button>
          </li>
        ))}
      </ul>
      {left > 0 && (
        <p role="status" className="m-0 text-[12px] text-meta">
          {left}개는 그대로 뒀어요. 그사이 내용이 바뀌었거나, 캘린더에 다시
          있거나, 캘린더가 답하지 않았어요. 다음 동기화 뒤에 다시 확인해 주세요.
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
    { key: "username", name: "애플 ID", placeholder: "name@example.com" },
    { key: "calendar_name", name: "Argos 캘린더 이름", placeholder: "Argos" },
  ],
  canvas: [
    {
      key: "url",
      name: "LMS 주소",
      placeholder: "https://canvas.example.edu",
    },
  ],
  github: [
    {
      key: "api_url",
      name: "API 주소",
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
    .map(([k, n]) => `${COUNT[k] ?? k} ${n}`)
    .join(" · ");
  const state = status.state ?? "never";
  const id = `connector-${key}`;
  const otherCalendars = (status.calendars ?? []).filter((c) => !c.writable);

  return (
    <li className="flex flex-col gap-3 border-b border-line-soft py-4 first:pt-0 last:border-b-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={id} className="m-0 text-[15px] font-medium text-ink">
          {connector.label}
        </h3>
        {status.account && <Chip>{status.account}</Chip>}
        <span className="ml-auto flex items-center gap-2">
          <button
            type="button"
            className={btn.outline}
            disabled={!connector.enabled || connector.running}
            onClick={() => sync.mutate(key)}
          >
            {connector.running ? "동기화 중…" : "지금 동기화"}
          </button>
          <Check
            checked={connector.enabled}
            disabled={busy}
            onChange={(enabled) => patch({ enabled })}
          >
            켜기
          </Check>
        </span>
      </div>
      <p className="m-0 text-[12px] text-meta">{DESCRIPTION[key]}</p>
      <p
        className={`m-0 text-[12px] ${state === "error" ? "text-danger" : "text-text-2"}`}
        aria-live="polite"
      >
        {STATE[state] ?? state}
        {state === "error" && status.last_error ? `: ${status.last_error}` : ""}
        {status.last_sync_at
          ? ` · 마지막 성공 ${formatTime(status.last_sync_at)}`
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
            {connector.has_secret ? " (저장됨)" : ""}
          </span>
          <input
            className={field}
            type="password"
            value={secret}
            placeholder={connector.has_secret ? "바꿀 때만 적어 주세요" : ""}
            autoComplete="new-password"
            onChange={(event) => setSecret(event.target.value)}
          />
        </label>
        <div className="col-span-full flex flex-wrap items-center gap-2">
          <span className="min-w-0 flex-1 text-[12px] text-meta">
            {SECRET[key].hint} 키체인에 저장해요.
          </span>
          <button type="submit" className={btn.outline} disabled={busy}>
            저장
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
              스페이스별 캘린더로 나누기
            </Check>
            <Check
              checked={flag(settings, "push_tasks")}
              disabled={busy}
              onChange={(v) => patch({ settings: { push_tasks: v } })}
            >
              할 일 마감도 캘린더에 올리기
            </Check>
          </div>
          {otherCalendars.length > 0 && (
            <div className="flex flex-col gap-1">
              <span className={label}>가져올 캘린더 (읽기만)</span>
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
          <span className={label}>과목 → 스페이스</span>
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
            <span className={label}>가져올 스페이스</span>
            <SelectMenu
              label="GitHub 스페이스"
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
              맡은 이슈
            </Check>
            <Check
              checked={flag(settings, "reviews")}
              disabled={busy}
              onChange={(v) => patch({ settings: { reviews: v } })}
            >
              리뷰 요청
            </Check>
            <Check
              checked={flag(settings, "notifications")}
              disabled={busy}
              onChange={(v) => patch({ settings: { notifications: v } })}
            >
              알림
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
      <h2 id="connectors" className="m-0 text-[15px] font-medium text-ink">
        외부 연결
      </h2>
      <ul className="m-0 flex list-none flex-col p-0">
        {connectors.map((c) => (
          <ConnectorCard key={c.key} connector={c} />
        ))}
      </ul>
    </section>
  );
}
