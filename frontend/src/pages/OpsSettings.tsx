import { useEffect, useState } from "react";
import {
  useAgents,
  useBackupKeep,
  useBackupNow,
  useDreamSettings,
  useInstallService,
  useNotifySettings,
  useNotifyTargets,
  useOps,
  usePrepareUninstall,
  useSaveDreamSettings,
  useSaveNotify,
  useSendDigest,
  useTestNotify,
  useUninstallService,
} from "../api";
import { fmt } from "../dates";
import {
  checkUpdate,
  inDesktopApp,
  restartToUpdate,
  type UpdateState,
  uninstallApp,
  updateStatus,
} from "../desktop";
import { t, tr, tt } from "../i18n";
import { btn, card, Dialog, ErrorText, field, label, SelectMenu } from "../ui";
import { ChangelogButton } from "../whatsNew";

const WEEKDAYS = [
  tr("월"),
  tr("화"),
  tr("수"),
  tr("목"),
  tr("금"),
  tr("토"),
  tr("일"),
];
const HOURS = Array.from({ length: 24 }, (_, h) => h);
// The digest is skipped after noon, so later hours would never send.
const MORNING_HOURS = HOURS.filter((h) => h < 12);

/** Notices and the weekly review (where they go, when). PLAN Phase 11. */
export function NotifySection() {
  const current = useNotifySettings();
  const save = useSaveNotify();
  const test = useTestNotify();
  const targets = useNotifyTargets(Boolean(current.data?.hermes_available));
  const agents = useAgents();
  const sendDigest = useSendDigest();
  const [permission, setPermission] = useState(
    "Notification" in window ? Notification.permission : "unsupported",
  );
  const data = current.data;
  if (!data) return null;

  const change = (patch: Partial<typeof data>) =>
    save.mutate({
      hermes_target:
        patch.hermes_target !== undefined
          ? patch.hermes_target
          : data.hermes_target,
      weekly_review_weekday:
        patch.weekly_review_weekday ?? data.weekly_review_weekday,
      weekly_review_hour: patch.weekly_review_hour ?? data.weekly_review_hour,
      morning_digest_enabled:
        patch.morning_digest_enabled ?? data.morning_digest_enabled,
      morning_digest_hour:
        patch.morning_digest_hour ?? data.morning_digest_hour,
      morning_digest_agent:
        patch.morning_digest_agent ?? data.morning_digest_agent,
    });
  const known = targets.data?.some((t) => t.target === data.hermes_target);

  return (
    <section
      aria-label={tr("알림")}
      className={`${card} flex w-full flex-col gap-4 p-6`}
    >
      <h2 className="m-0 text-[20px] font-light tracking-[-0.02em] text-ink">
        {tr("알림")}
      </h2>
      <p className="m-0 text-[13px] leading-relaxed text-text-3">
        {t(
          `마감 3일 전·하루 전·지난 후, 오래 둔 인박스(매일 ${data.digest_hour}시 이후 한 번), 날짜 없는 할 일을 알려 드려요. 사이드바 "알림"에 모이고, 켜 두면 메신저로도 보내요.`,
          `Get alerts for tasks due in three days or tomorrow, overdue tasks, older Inbox items (once daily after ${data.digest_hour}:00), and tasks without due dates. They appear under Notifications and can also be sent through your messenger.`,
        )}
      </p>
      <div className="flex flex-col gap-1">
        <label htmlFor="notify-target" className={label}>
          {tr("메신저로 보내기 (Hermes)")}
        </label>
        {data.hermes_available ? (
          <div className="flex items-center gap-2">
            <SelectMenu
              id="notify-target"
              className={`${field} min-w-0 grow`}
              value={data.hermes_target ?? ""}
              disabled={save.isPending}
              onChange={(value) => change({ hermes_target: value || null })}
              options={[
                { value: "", label: tr("보내지 않음 (앱 안에서만)") },
                ...(targets.data ?? []).map((t) => ({
                  value: t.target,
                  label: t.label,
                })),
                ...(data.hermes_target && !known
                  ? [{ value: data.hermes_target, label: data.hermes_target }]
                  : []),
              ]}
            />
            <button
              type="button"
              className={`${btn.outline} shrink-0`}
              disabled={!data.hermes_target || test.isPending}
              onClick={() =>
                data.hermes_target && test.mutate(data.hermes_target)
              }
            >
              {test.isPending
                ? tr("보내는 중…")
                : test.isSuccess
                  ? tr("보냈어요")
                  : tr("테스트")}
            </button>
          </div>
        ) : (
          <span className="text-[12.5px] text-text-3">
            {tr("Hermes가 설치되어 있지 않아 앱 안에서만 알려요.")}
          </span>
        )}
        {targets.isLoading && data.hermes_available && (
          <span className="text-[11.5px] text-meta">
            {tr("Hermes에 연결된 채널을 불러오는 중…")}
          </span>
        )}
      </div>
      <div className="flex flex-col gap-1">
        <span className={label}>{tr("브라우저 알림 (창이 뒤에 있을 때)")}</span>
        {permission === "granted" ? (
          <span className="text-[12.5px] text-text-3">
            {tr("켜져 있어요.")}
          </span>
        ) : permission === "unsupported" ? (
          <span className="text-[12.5px] text-text-3">
            {tr("이 브라우저는 알림을 지원하지 않아요.")}
          </span>
        ) : (
          <div>
            <button
              type="button"
              className={btn.outline}
              disabled={permission === "denied"}
              onClick={() =>
                void Notification.requestPermission().then(setPermission)
              }
            >
              {permission === "denied"
                ? tr("브라우저 설정에서 막혀 있어요")
                : tr("브라우저 알림 켜기")}
            </button>
          </div>
        )}
      </div>
      <div className="flex flex-col gap-1">
        <span className={label}>{tr("주간 리뷰 (리뷰 화면에 표시)")}</span>
        <div className="flex flex-wrap items-center gap-2 text-[13.5px] text-text">
          <span className="shrink-0 whitespace-nowrap">{tr("매주")}</span>
          <SelectMenu
            ariaLabel={tr("리뷰 요일")}
            className={`${field} min-w-28 flex-1`}
            value={String(data.weekly_review_weekday)}
            onChange={(value) =>
              change({ weekly_review_weekday: Number(value) })
            }
            options={[
              ...WEEKDAYS.map((d, i) => ({
                value: String(i),
                label: (
                  <>
                    {d}
                    {tr("요일")}
                  </>
                ),
              })),
            ]}
          />
          <SelectMenu
            ariaLabel={tr("리뷰 시각")}
            className={`${field} min-w-24 flex-1`}
            value={String(data.weekly_review_hour)}
            onChange={(value) => change({ weekly_review_hour: Number(value) })}
            options={[
              ...HOURS.map((h) => ({
                value: String(h),
                label: (
                  <>
                    {h}
                    {tr("시")}
                  </>
                ),
              })),
            ]}
          />
        </div>
      </div>
      <div className="flex flex-col gap-2">
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-1 accent-[var(--ink)]"
            checked={data.morning_digest_enabled}
            onChange={(e) =>
              change({ morning_digest_enabled: e.target.checked })
            }
          />
          <span>
            {tr("아침 요약", "Morning digest")}
            <span className="block text-xs text-meta">
              {tr(
                "매일 아침 일정·마감·LMS 소식·챙길 것을 고른 에이전트가 정리해 오늘 채널과 메신저로 보내요. 정오가 지나면 그날은 건너뛰어요.",
                "Each morning the chosen agent sums up events, deadlines, LMS news and things to tidy up, in Today and the messenger. Skipped after noon.",
              )}
            </span>
          </span>
        </label>
        <div className="flex flex-wrap items-center gap-2 text-[13.5px] text-text">
          <SelectMenu
            ariaLabel={tr("아침 요약 시각", "Morning digest time")}
            className={`${field} min-w-24 flex-1`}
            value={String(data.morning_digest_hour)}
            onChange={(value) => change({ morning_digest_hour: Number(value) })}
            options={[
              ...MORNING_HOURS.map((h) => ({
                value: String(h),
                label: (
                  <>
                    {h}
                    {tr("시")}
                  </>
                ),
              })),
            ]}
          />
          <SelectMenu
            ariaLabel={tr("아침 요약 에이전트", "Morning digest agent")}
            className={`${field} min-w-32 flex-1`}
            value={data.morning_digest_agent}
            onChange={(value) => change({ morning_digest_agent: value })}
            options={[
              { value: "", label: tr("기본 에이전트", "Default agent") },
              ...(agents.data &&
              data.morning_digest_agent &&
              !agents.data.some((a) => a.name === data.morning_digest_agent)
                ? [
                    {
                      value: data.morning_digest_agent,
                      label: (
                        <>
                          {data.morning_digest_agent}{" "}
                          {tr("(삭제됨)", "(deleted)")}
                        </>
                      ),
                    },
                  ]
                : []),
              ...(agents.data ?? []).map((a) => ({
                value: a.name,
                label: a.display_name,
              })),
            ]}
          />
          <button
            type="button"
            className={btn.outline}
            disabled={sendDigest.isPending}
            onClick={() => sendDigest.mutate()}
          >
            {tr("지금 보내기", "Send now")}
          </button>
        </div>
      </div>
      <ErrorText
        error={save.error ?? test.error ?? targets.error ?? sendDigest.error}
      />
    </section>
  );
}

/** Backups and starting at login (PLAN Phase 11). */
export function OpsSection() {
  const ops = useOps();
  const backup = useBackupNow();
  const keep = useBackupKeep();
  const install = useInstallService();
  const uninstall = useUninstallService();
  const data = ops.data;
  if (!data) return null;
  const service = data.service as {
    supported: boolean;
    desktop: boolean;
    installed: boolean;
    running: boolean;
    plist: string;
    log: string;
    problem: string | null;
  };

  return (
    <section
      aria-label={tr("운영")}
      className={`${card} flex w-full flex-col gap-4 p-6`}
    >
      <h2 className="m-0 text-[20px] font-light tracking-[-0.02em] text-ink">
        {tr("백업과 자동 실행")}
      </h2>
      <div className="flex flex-col gap-2 rounded-2xl border border-line-soft px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="grow text-[13.5px] text-ink">
            {tr("데이터베이스 백업 (매일)")}
          </span>
          <button
            type="button"
            className={btn.outline}
            disabled={backup.isPending}
            onClick={() => backup.mutate(undefined)}
          >
            {tr("지금 백업")}
          </button>
        </div>
        <span className="text-[12px] text-text-3">
          {data.backup_last
            ? tt`마지막 ${fmt(data.backup_last, "M/d HH:mm")} · ${data.backup_count}개 보관 중`
            : tr("아직 백업이 없어요")}{" "}
          {tr("· 최근") + " "}
          <input
            aria-label={tr("보관 개수")}
            type="number"
            min={1}
            max={365}
            defaultValue={data.backup_keep}
            onBlur={(e) => {
              const value = Number(e.target.value);
              if (value >= 1 && value !== data.backup_keep) keep.mutate(value);
            }}
            className="mx-1 w-12 border-0 border-b border-line bg-transparent text-center font-mono text-[12px] text-text outline-none"
          />
          {tr("개 보관")}
        </span>
        <span className="font-mono text-[11px] break-all text-meta">
          {data.backup_dir}
        </span>
        {data.backup_error && (
          <span className="text-[12px] text-danger">{data.backup_error}</span>
        )}
      </div>
      <div className="flex flex-col gap-2 rounded-2xl border border-line-soft px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="grow text-[13.5px] text-ink">
            {service.desktop
              ? tr("로그인할 때 Argos 앱 열기")
              : tr("로그인할 때 Argos 자동 실행")}
          </span>
          <span className="text-[12px] text-text-3">
            {!service.supported
              ? tr("macOS 전용")
              : service.installed
                ? service.desktop
                  ? tr("켜짐")
                  : service.running
                    ? tr("등록됨 · 실행 중")
                    : tr("등록됨 · 다음 로그인부터")
                : tr("꺼짐")}
          </span>
        </div>
        {service.desktop ? (
          <p className="m-0 text-[12px] leading-relaxed [overflow-wrap:anywhere] text-text-3">
            {tr(
              '로그인하면 Argos 앱이 메뉴 막대에서 조용히 켜져요. 창을 닫아도 서버는 계속 돌아서 아이패드 접속·동기화·알림이 이어져요. 끄려면 메뉴 막대 아이콘의 "Argos 종료". 기록은',
            ) + " "}
            <code>{service.log}</code>.
          </p>
        ) : (
          <p className="m-0 text-[12px] leading-relaxed [overflow-wrap:anywhere] text-text-3">
            {tr(
              "macOS의 launchd에 등록해 로그인하면 서버와 화면(make dev)을 켜고, 꺼지면 다시 켜요. 설정 파일은",
            ) + " "}
            <code>{service.plist}</code>
            {tr(", 기록은")} <code>{service.log}</code>
            {tr(
              '. 터미널에서 이미 켜 둔 Argos가 있으면 그걸 끈 뒤 "지금 시작"을 누르세요.',
            )}
          </p>
        )}
        {service.problem && (
          <span className="text-[12px] text-danger">{service.problem}</span>
        )}
        {service.supported && (
          <div className="flex gap-2">
            {service.installed ? (
              <>
                {!service.running && !service.desktop && (
                  <button
                    type="button"
                    className={btn.outline}
                    disabled={install.isPending}
                    onClick={() => install.mutate(true)}
                  >
                    {tr("지금 시작")}
                  </button>
                )}
                <button
                  type="button"
                  className={btn.ghost}
                  disabled={uninstall.isPending}
                  onClick={() =>
                    (service.desktop ||
                      confirm(
                        tr(
                          "자동 실행을 끌까요? 지금 launchd로 실행 중이면 멈춰요.",
                        ),
                      )) &&
                    uninstall.mutate(undefined)
                  }
                >
                  {tr("자동 실행 끄기")}
                </button>
              </>
            ) : (
              <button
                type="button"
                className={btn.outline}
                disabled={install.isPending}
                onClick={() => install.mutate(false)}
              >
                {tr("자동 실행 켜기")}
              </button>
            )}
          </div>
        )}
      </div>
      <ErrorText
        error={backup.error ?? keep.error ?? install.error ?? uninstall.error}
      />
    </section>
  );
}

/** The desktop app's version and automatic updates (PLAN Phase 12). */
export function AppUpdateSection() {
  const [state, setState] = useState<UpdateState | null>(null);
  useEffect(() => {
    if (!inDesktopApp()) return;
    const read = () => void updateStatus()?.then((s) => s && setState(s));
    read();
    const id = setInterval(read, 5000); // follow a download started in the background
    return () => clearInterval(id);
  }, []);
  // Outside the desktop app there is no update to manage, only the changelog.
  if (!inDesktopApp())
    return (
      <section
        aria-label={t("변경 내역", "What's new")}
        className={`${card} flex w-full items-center gap-3 p-6`}
      >
        <h2 className="m-0 grow text-[20px] font-light tracking-[-0.02em] text-ink">
          {t("변경 내역", "What's new")}
        </h2>
        <ChangelogButton />
      </section>
    );
  if (!state) return null;

  const status = state.checking
    ? tr("확인하는 중…")
    : state.ready
      ? tt`${state.available} 설치됨 · 다시 시작하면 적용돼요`
      : state.available
        ? tt`${state.available} 받는 중…`
        : state.error
          ? state.error
          : state.checked_at
            ? tt`최신 버전이에요 · ${fmt(new Date(state.checked_at * 1000), "M/d HH:mm")} 확인`
            : tr("곧 확인해요");

  return (
    <section
      aria-label={tr("앱 업데이트")}
      className={`${card} flex w-full flex-col gap-3 p-6`}
    >
      <div className="flex items-baseline gap-2">
        <h2 className="m-0 grow text-[20px] font-light tracking-[-0.02em] text-ink">
          {tr("앱 업데이트")}
        </h2>
        <ChangelogButton />
      </div>
      <p className="m-0 text-[13px] leading-relaxed text-text-3">
        {tr(
          "새 버전이 나오면 알아서 받아 설치해 두고, 다음에 다시 시작할 때 적용해요(6시간마다 확인). 데이터는 그대로이고, 업데이트 전에 DB를 백업해요.",
        )}
      </p>
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-line-soft px-4 py-3">
        <span className="font-mono text-[13px] text-ink">v{state.current}</span>
        <span
          className={`grow text-[12.5px] ${state.error && !state.checking ? "text-danger" : "text-text-3"}`}
        >
          {status}
        </span>
        {state.ready ? (
          <button
            type="button"
            className={btn.cta}
            onClick={() => void restartToUpdate()}
          >
            {tr("다시 시작해 업데이트")}
          </button>
        ) : (
          <button
            type="button"
            className={btn.outline}
            disabled={state.checking}
            onClick={() => {
              setState({ ...state, checking: true });
              void checkUpdate()?.then((s) => s && setState(s));
            }}
          >
            {tr("지금 확인")}
          </button>
        )}
      </div>
    </section>
  );
}

/** "Argos 완전 삭제" (desktop app): everything Argos put on this Mac, in one place. */
export function UninstallSection() {
  const [open, setOpen] = useState(false);
  const [deleteData, setDeleteData] = useState(true);
  const [failed, setFailed] = useState<string | null>(null);
  const prepare = usePrepareUninstall();
  if (!inDesktopApp()) return null;

  const run = () =>
    prepare.mutate(undefined, {
      onSuccess: () =>
        void uninstallApp(deleteData)?.then(
          (error) => error && setFailed(error),
        ),
    });

  return (
    <section
      aria-label={tr("Argos 삭제")}
      className={`${card} flex w-full flex-col gap-3 p-6`}
    >
      <h2 className="m-0 text-[20px] font-light tracking-[-0.02em] text-ink">
        {tr("Argos 삭제")}
      </h2>
      <p className="m-0 text-[13px] leading-relaxed text-text-3">
        {tr(
          "앱만 휴지통에 버리면 에이전트에 등록한 MCP·스킬, 로그인 시 자동 실행, 키체인 암호가 남아요. 여기서 지우면 그것까지 한 번에 정리해요.",
        )}
      </p>
      <div>
        <button
          type="button"
          className={btn.danger}
          onClick={() => setOpen(true)}
        >
          {tr("Argos 완전 삭제…")}
        </button>
      </div>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={tr("Argos 완전 삭제")}
      >
        <div className="flex flex-col gap-4 text-[13.5px] leading-relaxed text-text">
          <ul className="m-0 flex flex-col gap-1 pl-5 text-text-3">
            <li>
              {tr("Claude Code·Codex·Hermes에서 Argos MCP와 argos 스킬 제거")}
            </li>
            <li>
              {tr("로그인 시 자동 실행 해제, 키체인의 iCloud 앱 암호 삭제")}
            </li>
            <li>{tr("앱과 캐시를 휴지통으로 옮기고 종료")}</li>
          </ul>
          <label className="flex items-start gap-2">
            <input
              type="checkbox"
              checked={deleteData}
              onChange={(e) => setDeleteData(e.target.checked)}
              className="mt-1 accent-[var(--ink)]"
            />
            <span>
              {tr("내 데이터도 휴지통으로 (일정·할 일·메모·대화·백업)") + " "}
              <span className="block text-[12px] text-meta">
                {tr("끄면 다시 설치했을 때 그대로 이어 쓸 수 있어요.")}
              </span>
            </span>
          </label>
          <p className="m-0 text-[12px] text-meta">
            {tr("휴지통을 비우기 전까지는 되돌릴 수 있어요.")}
          </p>
          <ErrorText error={prepare.error} />
          {failed && (
            <p className="m-0 text-[12px] whitespace-pre-wrap text-danger">
              {tr("일부를 옮기지 못했어요:") + " "}
              {failed}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              className={btn.ghost}
              onClick={() => setOpen(false)}
            >
              {tr("취소")}
            </button>
            <button
              type="button"
              className={btn.danger}
              disabled={prepare.isPending}
              onClick={run}
            >
              {prepare.isPending ? tr("정리하는 중…") : tr("삭제")}
            </button>
          </div>
        </div>
      </Dialog>
    </section>
  );
}

const DREAM_HOURS = [0, 2, 4, 8, 12, 24];

/** Dreaming (v0.3): how often Argos reflects in the background and proposes ideas on
 * the Today page. Uses the inbox classifier's chat model. */
export function DreamingSection() {
  const current = useDreamSettings();
  const save = useSaveDreamSettings();
  const data = current.data;
  if (!data) return null;
  const hours = DREAM_HOURS.includes(data.interval_hours)
    ? DREAM_HOURS
    : [...DREAM_HOURS, data.interval_hours].sort((a, b) => a - b);
  return (
    <section
      aria-label={tr(
        "주기적 제안 생성 (Dreaming)",
        "Periodic ideas (Dreaming)",
      )}
      className={`${card} flex w-full flex-col gap-4 p-6`}
    >
      <h2 className="m-0 text-[20px] font-light tracking-[-0.02em] text-ink">
        {tr("주기적 제안 생성 (Dreaming)", "Periodic ideas (Dreaming)")}
      </h2>
      <p className="m-0 text-[13px] leading-relaxed text-text-3">
        {tr(
          "Argos가 틈틈이 일정·마감·메모·기억을 돌아보고 오늘 화면 “같이 정할 일”에 제안을 올려요. 인박스 분류의 채팅 모델을 쓰고, 자동으로는 이 기기나 내 네트워크의 모델일 때만 생각해요. 클라우드 모델은 “새로 생각해보기”를 눌렀을 때만 보내요.",
          "Every so often Argos looks over your events, deadlines, notes and memories and adds ideas to “Let's decide” on Today. It uses the inbox classifier's chat model and thinks on its own only when that model runs on this device or your local network. A cloud model gets your context only when you press “Think of new ideas”.",
        )}
      </p>
      <div className="flex flex-col gap-1">
        <label htmlFor="dream-interval" className={label}>
          {tr("생각하는 주기", "How often")}
        </label>
        <SelectMenu
          id="dream-interval"
          className={field}
          value={String(data.interval_hours)}
          disabled={save.isPending}
          onChange={(value) => save.mutate({ interval_hours: Number(value) })}
          options={hours.map((h) => ({
            value: String(h),
            label:
              h === 0 ? tr("끄기", "Off") : tr(`${h}시간마다`, `Every ${h}h`),
          }))}
        />
      </div>
      {!data.model_ready && (
        <p className="m-0 text-[12.5px] text-meta">
          {tr(
            "지금은 생각할 모델이 없어요. 위 “인박스 분류”에서 채팅 모델을 고르면 시작해요.",
            "No model to think with yet. Pick a chat model under “Inbox classifier” above.",
          )}
        </p>
      )}
      <ErrorText error={save.error} />
    </section>
  );
}
