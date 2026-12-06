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
  SelectMenu,
} from "../../ui";

const OBJECTS = [
  { value: "task", label: "할 일" },
  { value: "event", label: "일정" },
  { value: "message", label: "메시지" },
  { value: "memory", label: "기억" },
];

const KINDS = [
  { value: "", label: "모든 변화" },
  { value: "created", label: "생겼을 때" },
  { value: "updated", label: "바뀌었을 때" },
  { value: "deleted", label: "지워졌을 때" },
] as const;

const RUN_STATUS: Record<string, string> = {
  pending: "대기",
  starting: "시작하는 중",
  started: "실행함",
  error: "실패",
  skipped: "건너뜀",
};

const objectName = (value?: string | null) =>
  OBJECTS.find((o) => o.value === value)?.label ?? value ?? "모든 객체";

function trigger(rule: Automation): string {
  if (rule.trigger_kind === "cron") return `반복 · ${rule.cron_expr ?? ""}`;
  const f = rule.event_filter ?? {};
  const kind = KINDS.find((k) => k.value === (f.kind ?? ""))?.label;
  return `변화 · ${objectName(f.object_type)} ${kind}${f.actor ? ` · ${f.actor}` : ""}`;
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
            aria-label={`${rule.name} 켜기`}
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
        {rule.require_approval && <Chip>승인 후 실행</Chip>}
        <span className="ml-auto flex items-center gap-1">
          <button
            type="button"
            className={btn.ghost}
            disabled={run.isPending}
            onClick={() => run.mutate(rule.id)}
          >
            지금 실행
          </button>
          <button
            type="button"
            className={btn.ghost}
            onClick={() => setConfirm(true)}
          >
            지우기
          </button>
        </span>
      </div>
      <span className="text-[12px] text-meta">
        {trigger(rule)}
        {rule.enabled && rule.next_run_at
          ? ` · 다음 ${formatTime(rule.next_run_at)}`
          : ""}
        {last
          ? ` · 최근 ${formatTime(last.created_at)} ${RUN_STATUS[last.status] ?? last.status}${last.error ? ` (${last.error})` : ""}`
          : ""}
      </span>
      <ErrorText error={update.error ?? run.error ?? remove.error} />
      <ConfirmDialog
        open={confirm}
        title="자동화 지우기"
        message={`'${rule.name}' 자동화를 지울까요? 활동 기록에서 되돌릴 수 있어요.`}
        confirm="지우기"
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
      aria-label="새 자동화"
    >
      <div className="grid grid-cols-2 gap-x-4 gap-y-3 max-md:grid-cols-1">
        <label className="flex flex-col gap-1">
          <span className={label}>이름</span>
          <input
            className={field}
            required
            value={form.name}
            placeholder="평일 아침 정리"
            onChange={(e) => set({ name: e.target.value })}
          />
        </label>
        <div className="flex flex-col gap-1">
          <span className={label}>언제</span>
          <SelectMenu
            label="언제"
            value={form.trigger_kind}
            options={[
              { value: "cron", label: "정해진 시각마다" },
              { value: "event", label: "무언가 바뀌면" },
            ]}
            onChange={(trigger_kind) => set({ trigger_kind })}
          />
        </div>
        {form.trigger_kind === "cron" ? (
          <label className="col-span-full flex flex-col gap-1">
            <span className={label}>반복 (분 시 일 월 요일)</span>
            <input
              className={`${field} font-mono`}
              required
              value={form.cron_expr}
              placeholder="0 8 * * 1-5"
              onChange={(e) => set({ cron_expr: e.target.value })}
            />
            <span className="text-[12px] text-meta">
              예: 0 8 * * 1-5 → 평일 오전 8시, */30 9-18 * * * → 9~18시 30분마다
            </span>
          </label>
        ) : (
          <>
            <div className="flex flex-col gap-1">
              <span className={label}>무엇이</span>
              <SelectMenu
                label="무엇이"
                value={form.object_type}
                options={OBJECTS}
                onChange={(object_type) => set({ object_type })}
              />
            </div>
            <div className="flex flex-col gap-1">
              <span className={label}>어떻게</span>
              <SelectMenu
                label="어떻게"
                value={form.kind}
                options={[...KINDS]}
                onChange={(kind) => set({ kind })}
              />
            </div>
            <label className="col-span-full flex flex-col gap-1">
              <span className={label}>누가 (선택, 앞부분만 맞으면 돼요)</span>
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
          <span className={label}>스페이스</span>
          <SelectMenu
            label="스페이스"
            value={form.space_id || undefined}
            options={usable.map((s) => ({ value: s.id, label: s.name }))}
            onChange={(space_id) => set({ space_id })}
          />
        </div>
        <div className="flex flex-col gap-1">
          <span className={label}>봇</span>
          <SelectMenu
            label="봇"
            value={form.bot_id}
            options={[
              { value: "", label: "기본 봇" },
              ...bots.map((b) => ({ value: b.id, label: b.display_name })),
            ]}
            onChange={(bot_id) => set({ bot_id })}
          />
        </div>
        <label className="col-span-full flex flex-col gap-1">
          <span className={label}>
            봇에게 보낼 말 ({"{title}"}, {"{summary}"}를 쓸 수 있어요)
          </span>
          <textarea
            className={`${field} h-auto min-h-[72px] resize-y py-2`}
            required
            value={form.prompt_template}
            placeholder="오늘 할 일을 정리해서 계획 초안을 만들어 줘"
            onChange={(e) => set({ prompt_template: e.target.value })}
          />
        </label>
      </div>
      <label className="flex items-center gap-2 text-[13px] text-text-2">
        <input
          type="checkbox"
          className="size-4 shrink-0 accent-[var(--cta)]"
          checked={form.require_approval}
          onChange={(e) => set({ require_approval: e.target.checked })}
        />
        봇이 무언가 바꾸기 전에 내 승인을 받기
      </label>
      <ErrorText error={create.error} />
      <div className="flex justify-end gap-2">
        <button type="button" className={btn.ghost} onClick={onDone}>
          취소
        </button>
        <button
          type="submit"
          className={btn.cta}
          disabled={create.isPending || !form.space_id}
        >
          만들기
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
      <div className="flex items-center gap-2">
        <h2
          id="automations"
          className="m-0 flex-1 text-[15px] font-medium text-ink"
        >
          자동화
        </h2>
        {!adding && (
          <button
            type="button"
            className={btn.outline}
            onClick={() => setAdding(true)}
          >
            새 자동화
          </button>
        )}
      </div>
      <p className="m-0 text-[12.5px] text-meta">
        정해진 시각이나 변화가 생기면 봇이 스페이스에 초안을 써요. 비공개
        스페이스의 변화는 그 스페이스의 자동화만 알아요.
      </p>
      {adding && <NewRule onDone={() => setAdding(false)} />}
      {rules.length === 0 && !adding ? (
        <Empty>아직 자동화가 없어요.</Empty>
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
