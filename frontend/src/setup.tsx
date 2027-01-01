import {
  type CSSProperties,
  type ReactNode,
  useEffect,
  useRef,
  useState,
} from "react";
import { useNavigate, useSearchParams } from "react-router";
import {
  useCreateSpace,
  useDeadlines,
  useDeleteDeadlines,
  useFinishSetup,
  useImportLegacy,
  useSetup,
  useSpaces,
} from "./api";
import { dragRegion } from "./desktop";
import { t } from "./i18n";
import { CheckIcon, DogIcon } from "./icons";
import { LanguageChoice } from "./language";
import { ConnectorsSection } from "./pages/settings/ConnectorsSection";
import { MlxModelsSection } from "./pages/settings/MlxModelsSection";
import { NotificationsSection } from "./pages/settings/NotificationsSection";
import { ProvidersSection } from "./pages/settings/ProvidersSection";
import { Toaster } from "./toast";
import {
  btn,
  ConfirmDialog,
  card,
  ErrorText,
  field,
  Skeleton,
  usePageName,
} from "./ui";
import { formatWhen } from "./when";

type Legacy = NonNullable<
  NonNullable<ReturnType<typeof useSetup>["data"]>["legacy"]
>;
type StepId =
  | "welcome"
  | "import"
  | "model"
  | "space"
  | "connect"
  | "cleanup"
  | "notify"
  | "done";

const TITLES: Record<StepId, [string, string]> = {
  welcome: [
    t("Argos 0.4에 오신 걸 환영해요", "Welcome to Argos 0.4"),
    t(
      "이 Mac에서 도는 나만의 AI OS로 새로 만들었어요. 몇 가지만 정하면 바로 쓸 수 있어요.",
      "Rebuilt as your own AI OS that runs on this Mac. Choose a few things and you're ready to go.",
    ),
  ],
  import: [
    t("쓰던 설정 가져오기", "Import your old settings"),
    t(
      "0.3에서 쓰던 연결이 이 Mac에 남아 있어요. 예전 파일은 읽기만 해요. 키체인 접근을 물으면 허용해 주세요.",
      "The connections you used in 0.3 are still on this Mac. The old files are only read. If macOS asks for keychain access, allow it.",
    ),
  ],
  model: [
    t("모델 연결", "Connect a model"),
    t(
      "대화에 쓸 모델을 하나 이상 연결해요.",
      "Connect at least one model to chat with.",
    ),
  ],
  space: [
    t("첫 스페이스", "Your first space"),
    t(
      "과목이나 프로젝트처럼 주제별로 스페이스를 만들어요.",
      "Make a space for each topic, such as a course or a project.",
    ),
  ],
  connect: [
    t("캘린더 · LMS", "Calendar · LMS"),
    t(
      "연결을 켜고 동기화한 뒤, LMS 과목이 들어갈 스페이스를 골라 주세요.",
      "Turn on a connection and sync it, then choose a space for each LMS course.",
    ),
  ],
  cleanup: [
    t("겹치는 마감 정리", "Remove duplicate deadlines"),
    t(
      "0.3이 캘린더에 올린 마감 중, 새 버전이 다시 올린 것만 보여요. 직접 적은 마감은 건드리지 않아요.",
      "These are deadlines 0.3 put in your calendar and this version added again. Deadlines you wrote yourself are left alone.",
    ),
  ],
  notify: [
    t("알림", "Notifications"),
    t(
      "마감과 승인 요청을 놓치지 않게 알려 줘요.",
      "Hear about deadlines and approval requests in time.",
    ),
  ],
  done: [
    t("준비 끝", "All set"),
    t(
      "설정에서 언제든 이 화면을 다시 열 수 있어요.",
      "You can open this guide again from Settings at any time.",
    ),
  ],
};

/** Entrance order for `.setup-item`. */
const order = (i: number) => ({ "--i": i }) as CSSProperties;

function Row({ i, children }: { i: number; children: ReactNode }) {
  return (
    <div
      className={`setup-item ${card} flex flex-col gap-2 px-4 py-3`}
      style={order(i)}
    >
      {children}
    </div>
  );
}

function Pick({
  checked,
  onChange,
  title,
  detail,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  title: string;
  detail: string;
}) {
  return (
    <label className="flex cursor-pointer items-center gap-3">
      <input
        type="checkbox"
        className="size-4 accent-cta"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span className="flex min-w-0 flex-col">
        <span className="text-[14px] font-medium text-ink">{title}</span>
        <span className="truncate text-[12.5px] text-meta">{detail}</span>
      </span>
    </label>
  );
}

function ImportStep({ legacy }: { legacy: Legacy }) {
  const [calendar, setCalendar] = useState(Boolean(legacy.calendar));
  const [lms, setLms] = useState(Boolean(legacy.lms));
  const [models, setModels] = useState(() =>
    Object.fromEntries(
      legacy.providers.map((p) => [
        p.id,
        { on: Boolean(p.model_id), model: p.model_id ?? "" },
      ]),
    ),
  );
  const run = useImportLegacy();
  const chosen = legacy.providers
    .filter((p) => models[p.id]?.on)
    .map((p) => ({ id: p.id, model_id: models[p.id]?.model.trim() ?? "" }));
  const incomplete = chosen.some((p) => !p.model_id);
  if (run.data) {
    return (
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {run.data.results.map((r, i) => (
          <li
            key={r.item}
            className={`setup-item ${card} flex items-center gap-3 px-4 py-3`}
            style={order(i * 2)}
          >
            <span
              className={`setup-check inline-flex size-6 shrink-0 items-center justify-center rounded-full ${r.ok ? "bg-cta text-on-cta" : "bg-inset text-meta"}`}
              style={order(i * 2)}
            >
              {r.ok ? <CheckIcon size={14} /> : "–"}
            </span>
            <span className="text-[14px] font-medium text-ink">{r.label}</span>
            <span className="ml-auto text-right text-[12.5px] text-meta">
              {r.message}
            </span>
          </li>
        ))}
      </ul>
    );
  }
  let i = 0;
  return (
    <div className="flex flex-col gap-2">
      {legacy.calendar && (
        <Row i={i++}>
          <Pick
            checked={calendar}
            onChange={setCalendar}
            title={t("iCloud 캘린더", "iCloud Calendar")}
            detail={legacy.calendar.username}
          />
        </Row>
      )}
      {legacy.lms && (
        <Row i={i++}>
          <Pick
            checked={lms}
            onChange={setLms}
            title={t("학교 LMS", "School LMS")}
            detail={legacy.lms.url}
          />
        </Row>
      )}
      {legacy.providers.map((p) => {
        const value = models[p.id] ?? { on: false, model: "" };
        const set = (patch: Partial<typeof value>) =>
          setModels({ ...models, [p.id]: { ...value, ...patch } });
        return (
          <Row key={p.id} i={i++}>
            <Pick
              checked={value.on}
              onChange={(on) => set({ on })}
              title={p.name}
              detail={t(
                `모델 연결 · ${p.kind}`,
                `Model connection · ${p.kind}`,
              )}
            />
            {value.on && (
              <input
                className={field}
                aria-label={t(
                  `${p.name} 모델 이름`,
                  `Model name for ${p.name}`,
                )}
                placeholder={t(
                  "모델 이름 (예: llama3.2)",
                  "Model name (e.g. llama3.2)",
                )}
                value={value.model}
                onChange={(e) => set({ model: e.target.value })}
              />
            )}
          </Row>
        );
      })}
      {run.error && <ErrorText error={run.error} />}
      <button
        type="button"
        className={`${btn.cta} self-end`}
        disabled={
          run.isPending || incomplete || !(calendar || lms || chosen.length)
        }
        onClick={() => run.mutate({ calendar, lms, providers: chosen })}
      >
        {run.isPending
          ? t("가져오는 중…", "Importing…")
          : t("선택한 항목 가져오기", "Import selected")}
      </button>
    </div>
  );
}

function SpaceStep() {
  const { data: spaces = [] } = useSpaces();
  const create = useCreateSpace();
  const [name, setName] = useState("");
  const own = spaces.filter(
    (s) => s.kind !== "system" && s.kind !== "personal",
  );
  return (
    <div className="flex flex-col gap-4">
      <ul className="m-0 flex list-none flex-wrap gap-2 p-0">
        {own.map((s) => (
          <li
            key={s.id}
            className="pop-in rounded-full bg-inset px-3 py-1 text-[13px] text-text-2"
          >
            # {s.name}
          </li>
        ))}
      </ul>
      <form
        className="flex items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (name.trim())
            create.mutate(
              { name: name.trim(), private: false },
              { onSuccess: () => setName("") },
            );
        }}
      >
        <input
          className={field}
          aria-label={t("스페이스 이름", "Space name")}
          placeholder={t("예: 알고리즘", "e.g. Algorithms")}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <button
          type="submit"
          className={btn.outline}
          disabled={create.isPending}
        >
          {t("추가", "Add")}
        </button>
      </form>
      {create.error && <ErrorText error={create.error} />}
    </div>
  );
}

function CleanupStep() {
  const found = useDeadlines();
  const remove = useDeleteDeadlines();
  const [kept, setKept] = useState<Set<string>>(new Set());
  const [asking, setAsking] = useState(false);
  const list = found.data ?? [];
  const hrefs = list.filter((d) => !kept.has(d.href)).map((d) => d.href);
  if (found.isPending) return <Skeleton />;
  return (
    <div className="flex flex-col gap-2">
      {found.error && <ErrorText error={found.error} />}
      {remove.data && (
        <p className="pop-in m-0 text-[13.5px] text-text">
          {t(
            `${remove.data.deleted}개를 지웠어요.`,
            `Deleted ${remove.data.deleted} ${remove.data.deleted === 1 ? "deadline" : "deadlines"}.`,
          )}
          {remove.data.kept > 0 &&
            t(
              ` ${remove.data.kept}개는 그사이 바뀌어서 그대로 뒀어요.`,
              ` Kept ${remove.data.kept} that changed in the meantime.`,
            )}
        </p>
      )}
      {!list.length && !found.error && (
        <p className="m-0 break-keep text-[13.5px] text-text-2">
          {t(
            "겹치는 마감이 없어요. 앞 단계에서 LMS와 캘린더를 차례로 동기화한 뒤 다시 확인해 주세요.",
            "No duplicate deadlines. Go back a step, sync the LMS and then the calendar, and check again.",
          )}
        </p>
      )}
      {list.map((d, i) => (
        <Row key={d.href} i={i}>
          <Pick
            checked={!kept.has(d.href)}
            onChange={(on) => {
              const next = new Set(kept);
              if (on) next.delete(d.href);
              else next.add(d.href);
              setKept(next);
            }}
            title={d.title}
            detail={`${d.due_at ? formatWhen(d.due_at) : t("마감 없음", "No deadline")} · ${d.calendar}`}
          />
        </Row>
      ))}
      {remove.error && <ErrorText error={remove.error} />}
      <div className="flex justify-end gap-2">
        <button
          type="button"
          className={btn.ghost}
          disabled={found.isFetching}
          onClick={() => found.refetch()}
        >
          {t("다시 확인", "Check again")}
        </button>
        {list.length > 0 && (
          <button
            type="button"
            className={btn.danger}
            disabled={!hrefs.length || remove.isPending}
            onClick={() => setAsking(true)}
          >
            {t(`${hrefs.length}개 지우기`, `Delete ${hrefs.length}`)}
          </button>
        )}
      </div>
      <ConfirmDialog
        open={asking}
        title={t("예전 마감을 지울까요?", "Delete the old deadlines?")}
        message={t(
          `iCloud 캘린더에서 ${hrefs.length}개를 지워요. 되돌릴 수 없어요.`,
          `This deletes ${hrefs.length} ${hrefs.length === 1 ? "deadline" : "deadlines"} from iCloud Calendar. It can't be undone.`,
        )}
        confirm={t("지우기", "Delete")}
        danger
        onClose={() => setAsking(false)}
        onConfirm={() => {
          setAsking(false);
          remove.mutate(hrefs);
        }}
      />
    </div>
  );
}

/** The first-run setup (`/setup`), one step at a time. Every step can be passed by. */
export function SetupPage() {
  usePageName(t("처음 설정", "Setup"));
  const { data: setup, error } = useSetup();
  const finish = useFinishSetup();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const heading = useRef<HTMLHeadingElement>(null);
  const [back, setBack] = useState(false);

  const legacy = setup?.legacy ?? null;
  const steps: StepId[] = [
    "welcome",
    ...(legacy && (legacy.calendar || legacy.lms || legacy.providers.length)
      ? (["import"] as const)
      : []),
    "model",
    "space",
    "connect",
    ...(legacy?.calendar && legacy.lms ? (["cleanup"] as const) : []),
    "notify",
    "done",
  ];
  const at = Math.max(0, steps.indexOf(params.get("step") as StepId));
  const step = steps[at] ?? "welcome";
  const go = (to: number) => {
    setBack(to < at);
    setParams({ step: steps[to] ?? "welcome" }, { replace: true });
  };
  // A new step is read out from its title.
  useEffect(() => {
    if (at > 0) heading.current?.focus();
  }, [at]);
  const leave = () =>
    finish.mutate(undefined, { onSuccess: () => navigate("/today") });

  if (!setup) {
    return (
      <div className="mx-auto max-w-xl p-8">
        {error ? <ErrorText error={error} /> : <Skeleton />}
      </div>
    );
  }
  const [title, lead] = TITLES[step];
  const hero = step === "welcome" || step === "done";
  return (
    <div className="flex h-full flex-col bg-page">
      <header
        data-tauri-drag-region={dragRegion()}
        className="flex items-center gap-4 px-6 pt-[calc(16px+env(safe-area-inset-top))] pb-2"
      >
        <div
          role="progressbar"
          aria-label={t("설정 진행", "Setup progress")}
          aria-valuemin={1}
          aria-valuemax={steps.length}
          aria-valuenow={at + 1}
          className="h-1 flex-1 overflow-hidden rounded-full bg-inset"
        >
          <div
            className="h-full rounded-full bg-cta transition-[width] duration-500 ease-out motion-reduce:transition-none"
            style={{ width: `${((at + 1) / steps.length) * 100}%` }}
          />
        </div>
        <button type="button" className={btn.ghost} onClick={leave}>
          {t("나중에 하기", "Do this later")}
        </button>
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div
          key={step}
          className={`mx-auto flex min-h-full max-w-2xl flex-col gap-6 px-6 py-8 ${hero ? "items-center justify-center text-center" : ""} ${back ? "setup-back" : "setup-next"}`}
        >
          {hero && (
            <span className="setup-mark relative inline-flex size-28 items-center justify-center rounded-full bg-card text-ink shadow-raised">
              {step === "welcome" ? (
                <DogIcon size={64} />
              ) : (
                <CheckIcon size={52} />
              )}
            </span>
          )}
          <div className="flex flex-col gap-2">
            <h1
              ref={heading}
              tabIndex={-1}
              className="setup-item m-0 break-keep text-[24px] font-semibold text-ink outline-none"
              style={order(1)}
            >
              {title}
            </h1>
            <p
              className="setup-item m-0 break-keep text-[14px] text-text-2"
              style={order(2)}
            >
              {lead}
            </p>
          </div>
          {step === "welcome" && (
            <>
              <div
                className="setup-item flex flex-col items-center gap-2"
                style={order(3)}
              >
                <LanguageChoice />
              </div>
              <button
                type="button"
                className={`${btn.cta} setup-item`}
                style={order(4)}
                onClick={() => go(at + 1)}
              >
                {t("시작하기", "Get started")}
              </button>
            </>
          )}
          {step === "done" && (
            <button
              type="button"
              className={`${btn.cta} setup-item`}
              style={order(4)}
              onClick={leave}
            >
              {t("Argos 열기", "Open Argos")}
            </button>
          )}
          {step === "import" && legacy && <ImportStep legacy={legacy} />}
          {step === "model" && (
            <>
              <ProvidersSection />
              <MlxModelsSection />
            </>
          )}
          {step === "space" && <SpaceStep />}
          {step === "connect" && <ConnectorsSection />}
          {step === "cleanup" && <CleanupStep />}
          {step === "notify" && <NotificationsSection />}
          {finish.error && <ErrorText error={finish.error} />}
        </div>
      </main>
      {!hero && (
        <footer className="flex justify-between border-t border-line-soft px-6 pt-3 pb-[calc(12px+env(safe-area-inset-bottom))]">
          <button
            type="button"
            className={btn.ghost}
            onClick={() => go(at - 1)}
          >
            {t("이전", "Back")}
          </button>
          <button
            type="button"
            className={btn.outline}
            onClick={() => go(at + 1)}
          >
            {t("다음", "Next")}
          </button>
        </footer>
      )}
      <Toaster />
    </div>
  );
}
