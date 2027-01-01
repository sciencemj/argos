import { type FormEvent, useState } from "react";
import {
  type Automation,
  type AutomationInput,
  useAutomations,
  useBots,
  useCreateAutomation,
  useDeleteAutomation,
  useRunAutomation,
  useSpaces,
  useUpdateAutomation,
} from "../../api";
import { t } from "../../i18n";
import {
  btn,
  Chip,
  ConfirmDialog,
  card,
  Empty,
  ErrorText,
  field,
  formatTime,
  label,
  SectionTitle,
  SelectMenu,
} from "../../ui";

const OBJECTS = [
  { value: "task", label: t("할 일", "Tasks") },
  { value: "event", label: t("일정", "Events") },
  { value: "message", label: t("메시지", "Messages") },
  { value: "memory", label: t("기억", "Memories") },
];

const KINDS = [
  { value: "", label: t("모든 변화", "Any change") },
  { value: "created", label: t("생겼을 때", "Created") },
  { value: "updated", label: t("바뀌었을 때", "Updated") },
  { value: "deleted", label: t("지워졌을 때", "Deleted") },
] as const;

const RUN_STATUS: Record<string, string> = {
  pending: t("대기", "waiting"),
  starting: t("시작하는 중", "starting"),
  started: t("실행함", "started"),
  error: t("실패", "failed"),
  skipped: t("건너뜀", "skipped"),
};

const objectName = (value?: string | null) =>
  OBJECTS.find((o) => o.value === value)?.label ??
  value ??
  t("모든 항목", "Anything");

function trigger(rule: Automation): string {
  if (rule.trigger_kind === "cron")
    return t(
      `반복 · ${rule.cron_expr ?? ""}`,
      `Repeats · ${rule.cron_expr ?? ""}`,
    );
  const f = rule.event_filter ?? {};
  const kind = KINDS.find((k) => k.value === (f.kind ?? ""))?.label;
  const actor = f.actor ? ` · ${f.actor}` : "";
  return t(
    `변화 · ${objectName(f.object_type)} ${kind}${actor}`,
    `On change · ${objectName(f.object_type)}: ${kind?.toLowerCase()}${actor}`,
  );
}

function RuleRow({ rule }: { rule: Automation }) {
  const update = useUpdateAutomation();
  const run = useRunAutomation();
  const remove = useDeleteAutomation();
  const [confirm, setConfirm] = useState(false);
  const { data: spaces = [] } = useSpaces();
  const space = spaces.find((s) => s.id === rule.space_id)?.name;
  const last = run.data ?? rule.last_run;
  return (
    <li className="flex flex-col gap-1.5 border-b border-line-soft py-3 last:border-b-0">
      <div className="flex min-h-9 flex-wrap items-center gap-2">
        <label className="flex items-center gap-2 text-[13.5px] font-medium text-ink">
          <input
            type="checkbox"
            className="size-4 shrink-0 accent-[var(--cta)]"
            checked={rule.enabled}
            disabled={update.isPending}
            aria-label={t(`${rule.name} 켜기`, `Turn on ${rule.name}`)}
            onChange={(event) =>
              update.mutate({
                id: rule.id,
                patch: { enabled: event.target.checked },
              })
            }
          />
          {rule.name}
        </label>
        {space && <Chip>{space}</Chip>}
        {rule.require_approval && (
          <Chip>{t("바꾸기 전에 승인", "Asks before changes")}</Chip>
        )}
        <span className="ml-auto flex items-center gap-1">
          <button
            type="button"
            className={btn.ghost}
            disabled={run.isPending}
            onClick={() => run.mutate(rule.id)}
          >
            {t("지금 실행", "Run now")}
          </button>
          <button
            type="button"
            className={btn.ghost}
            onClick={() => setConfirm(true)}
          >
            {t("지우기", "Delete")}
          </button>
        </span>
      </div>
      <span className="text-[12px] text-meta">
        {trigger(rule)}
        {rule.enabled && rule.next_run_at
          ? t(
              ` · 다음 ${formatTime(rule.next_run_at)}`,
              ` · Next: ${formatTime(rule.next_run_at)}`,
            )
          : ""}
        {last
          ? t(
              ` · 최근 ${formatTime(last.created_at)} `,
              ` · Last run: ${formatTime(last.created_at)}, `,
            ) +
            (RUN_STATUS[last.status] ?? last.status) +
            (last.error ? ` (${last.error})` : "")
          : ""}
      </span>
      <ErrorText error={update.error ?? run.error ?? remove.error} />
      <ConfirmDialog
        open={confirm}
        title={t("자동화를 지울까요?", "Delete this automation?")}
        message={t(
          `‘${rule.name}’ 자동화를 지우면 더는 실행되지 않아요. 활동에서 되돌릴 수 있어요.`,
          `“${rule.name}” will no longer run. You can undo this in Activity.`,
        )}
        confirm={t("지우기", "Delete")}
        danger
        onClose={() => setConfirm(false)}
        onConfirm={() => {
          setConfirm(false);
          remove.mutate(rule.id);
        }}
      />
    </li>
  );
}

function NewRule({ onDone }: { onDone: () => void }) {
  const create = useCreateAutomation();
  const { data: spaces = [] } = useSpaces();
  const { data: bots = [] } = useBots();
  const usable = spaces.filter((s) => s.kind !== "system");
  const [form, setForm] = useState({
    name: "",
    trigger_kind: "cron" as AutomationInput["trigger_kind"],
    cron_expr: "0 8 * * 1-5",
    object_type: "task",
    kind: "created",
    actor: "",
    space_id: usable.find((s) => s.kind === "personal")?.id ?? "",
    bot_id: "",
    prompt_template: "",
    require_approval: true,
  });
  const set = (patch: Partial<typeof form>) => setForm({ ...form, ...patch });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const cron = form.trigger_kind === "cron";
    create.mutate(
      {
        name: form.name.trim(),
        trigger_kind: form.trigger_kind,
        cron_expr: cron ? form.cron_expr : null,
        event_filter: cron
          ? null
          : {
              object_type: form.object_type,
              kind: (form.kind || null) as "created" | null,
              actor: form.actor.trim() || null,
            },
        space_id: form.space_id,
        bot_id: form.bot_id || null,
        prompt_template: form.prompt_template,
        require_approval: form.require_approval,
      },
      { onSuccess: onDone },
    );
  };

  return (
    <form
      className="flex flex-col gap-3 rounded-2xl border border-line-soft p-4"
      onSubmit={submit}
      aria-label={t("새 자동화", "New automation")}
    >
      <div className="grid grid-cols-2 gap-x-4 gap-y-3 max-md:grid-cols-1">
        <label className="flex flex-col gap-1">
          <span className={label}>{t("이름", "Name")}</span>
          <input
            className={field}
            required
            value={form.name}
            placeholder={t("평일 아침 정리", "Weekday morning plan")}
            onChange={(e) => set({ name: e.target.value })}
          />
        </label>
        <div className="flex flex-col gap-1">
          <span className={label}>{t("언제", "When")}</span>
          <SelectMenu
            label={t("언제", "When")}
            value={form.trigger_kind}
            options={[
              { value: "cron", label: t("정해진 시각마다", "On a schedule") },
              {
                value: "event",
                label: t("무언가 바뀌면", "When something changes"),
              },
            ]}
            onChange={(trigger_kind) => set({ trigger_kind })}
          />
        </div>
        {form.trigger_kind === "cron" ? (
          <label className="col-span-full flex flex-col gap-1">
            <span className={label}>
              {t(
                "반복 (분 시 일 월 요일)",
                "Repeat (minute hour day month weekday)",
              )}
            </span>
            <input
              className={`${field} font-mono`}
              required
              value={form.cron_expr}
              placeholder="0 8 * * 1-5"
              onChange={(e) => set({ cron_expr: e.target.value })}
            />
            <span className="text-[12px] text-meta">
              {t(
                "예: 0 8 * * 1-5 → 평일 오전 8시, */30 9-18 * * * → 9~18시 30분마다",
                "e.g. 0 8 * * 1-5 → weekdays at 08:00; */30 9-18 * * * → every 30 minutes, 09:00 to 18:30",
              )}
            </span>
          </label>
        ) : (
          <>
            <div className="flex flex-col gap-1">
              <span className={label}>{t("무엇이", "What")}</span>
              <SelectMenu
                label={t("무엇이", "What")}
                value={form.object_type}
                options={OBJECTS}
                onChange={(object_type) => set({ object_type })}
              />
            </div>
            <div className="flex flex-col gap-1">
              <span className={label}>{t("어떻게", "Change")}</span>
              <SelectMenu
                label={t("어떻게", "Change")}
                value={form.kind}
                options={[...KINDS]}
                onChange={(kind) => set({ kind })}
              />
            </div>
            <label className="col-span-full flex flex-col gap-1">
              <span className={label}>
                {t(
                  "누가 (선택, 앞부분만 맞으면 돼요)",
                  "By whom (optional, matches the start of the name)",
                )}
              </span>
              <input
                className={field}
                value={form.actor}
                placeholder="connector:canvas"
                onChange={(e) => set({ actor: e.target.value })}
              />
            </label>
          </>
        )}
        <div className="flex flex-col gap-1">
          <span className={label}>{t("스페이스", "Space")}</span>
          <SelectMenu
            label={t("스페이스", "Space")}
            value={form.space_id || undefined}
            options={usable.map((s) => ({ value: s.id, label: s.name }))}
            onChange={(space_id) => set({ space_id })}
          />
        </div>
        <div className="flex flex-col gap-1">
          <span className={label}>{t("봇", "Bot")}</span>
          <SelectMenu
            label={t("봇", "Bot")}
            value={form.bot_id}
            options={[
              { value: "", label: t("기본 봇", "Default bot") },
              ...bots.map((b) => ({ value: b.id, label: b.display_name })),
            ]}
            onChange={(bot_id) => set({ bot_id })}
          />
        </div>
        <label className="col-span-full flex flex-col gap-1">
          <span className={label}>
            {t(
              "봇에게 보낼 말 ({title}, {summary}를 쓸 수 있어요)",
              "Message to the bot (you can use {title} and {summary})",
            )}
          </span>
          <textarea
            className={`${field} h-auto min-h-[72px] resize-y py-2`}
            required
            value={form.prompt_template}
            placeholder={t(
              "오늘 할 일을 정리해서 계획 초안을 만들어 줘",
              "Go through today's tasks and draft a plan",
            )}
            onChange={(e) => set({ prompt_template: e.target.value })}
          />
        </label>
      </div>
      <label className="flex items-center gap-2 text-[13.5px] text-text-2">
        <input
          type="checkbox"
          className="size-4 shrink-0 accent-[var(--cta)]"
          checked={form.require_approval}
          onChange={(e) => set({ require_approval: e.target.checked })}
        />
        {t(
          "봇이 무언가 바꾸기 전에 내 승인을 받기",
          "Ask for my approval before the bot changes anything",
        )}
      </label>
      <ErrorText error={create.error} />
      <div className="flex justify-end gap-2">
        <button type="button" className={btn.ghost} onClick={onDone}>
          {t("취소", "Cancel")}
        </button>
        <button
          type="submit"
          className={btn.cta}
          disabled={create.isPending || !form.space_id}
        >
          {t("만들기", "Create")}
        </button>
      </div>
    </form>
  );
}

/** Rules that start a bot turn on a schedule or when something changes. */
export function AutomationsSection() {
  const { data: rules = [] } = useAutomations();
  const [adding, setAdding] = useState(false);
  return (
    <section
      className={`${card} flex flex-col gap-3 p-5`}
      aria-labelledby="automations"
    >
      <SectionTitle
        id="automations"
        title={t("자동화", "Automations")}
        action={
          !adding && (
            <button
              type="button"
              className={btn.outline}
              onClick={() => setAdding(true)}
            >
              {t("새 자동화", "New automation")}
            </button>
          )
        }
        hint={t(
          "정해진 시각이 되거나 무언가 바뀌면 봇이 스페이스에 초안을 써요. 비공개 스페이스의 변화는 그 스페이스의 자동화만 알아요.",
          "At a set time, or when something changes, a bot writes a draft in the space. Changes in a private space are only seen by that space's own automations.",
        )}
      />
      {adding && <NewRule onDone={() => setAdding(false)} />}
      {rules.length === 0 && !adding ? (
        <Empty>{t("아직 자동화가 없어요.", "No automations yet.")}</Empty>
      ) : (
        <ul className="m-0 flex list-none flex-col p-0">
          {rules.map((rule) => (
            <RuleRow key={rule.id} rule={rule} />
          ))}
        </ul>
      )}
    </section>
  );
}
