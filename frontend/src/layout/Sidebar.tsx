import { type ReactNode, useState } from "react";
import { NavLink, useNavigate } from "react-router";
import {
  type Bot,
  useApprovals,
  useBots,
  useJobs,
  useRuns,
  useSpaces,
  useTasks,
} from "../api";
import { BotDialog } from "../botDialog";
import { BrowserSwitch } from "../browserPanel";
import { setCommandBar } from "../commandBar";
import { dragRegion } from "../desktop";
import {
  CalendarCheckIcon,
  ChartIcon,
  DogIcon,
  PanelLeftIcon,
  PencilIcon,
  PlusIcon,
  SettingsIcon,
  ShieldIcon,
  SunIcon,
} from "../icons";
import { AddSpaceDialog } from "../spaceDialogs";
import { BotDot, botColor, Count } from "../ui";
import { daysUntil, formatDay } from "../when";

const row =
  "flex h-[34px] items-center gap-2 rounded-lg px-2.5 text-[13.5px] break-keep transition-colors duration-150";
const smallIcon =
  "inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-text-3 hover:bg-inset hover:text-ink";

function Item({
  to,
  icon,
  children,
}: {
  to: string;
  icon?: ReactNode;
  children: ReactNode;
}) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        `${row} ${isActive ? "bg-inset font-medium text-ink" : "text-text-2 hover:bg-inset"}`
      }
    >
      {icon}
      {children}
    </NavLink>
  );
}

function Group({
  title,
  action,
  children,
}: {
  title: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="flex flex-col">
      <h2 className="m-0 flex h-7 items-center justify-between px-2.5 text-[12px] font-normal text-meta">
        {title}
        {action}
      </h2>
      {children}
    </section>
  );
}

/** The one navigation column (224px): search, system views, spaces, bots, settings.
 * `onCollapse` (desktop only) shows the button that hides it. */
export function Sidebar({ onCollapse }: { onCollapse?: () => void }) {
  const { data: spaces = [] } = useSpaces();
  const { data: jobs = [] } = useJobs();
  const { data: approvals = [] } = useApprovals();
  const { data: bots = [] } = useBots();
  const navigate = useNavigate();
  const [adding, setAdding] = useState(false);
  // undefined: closed; null: a new bot; a bot: edit it.
  const [editing, setEditing] = useState<Bot | null | undefined>(undefined);
  // Timers (e.g. the MLX idle unload) always run; they are not work in progress.
  const running = jobs.filter(
    (j) => j.status === "running" && j.kind !== "timer",
  ).length;
  const pending = approvals.length;
  const { data: tasks = [] } = useTasks();
  const { data: runs = [] } = useRuns(undefined, false);
  const busy = new Set(
    runs
      .filter((r) => r.status === "running" || r.status === "queued")
      .map((r) => r.bot_id),
  );
  const now = new Date();
  // Each space's nearest open due date.
  const next = new Map<string, Date>();
  let dueToday = 0;
  for (const t of tasks) {
    if (t.status === "done" || !t.due_at) continue;
    const at = new Date(t.due_at);
    if (daysUntil(at, now) <= 0) dueToday += 1;
    const best = next.get(t.space_id);
    if (!best || at < best) next.set(t.space_id, at);
  }
  return (
    <nav
      aria-label="사이드바"
      className="flex h-full min-h-0 flex-col gap-5 overflow-y-auto border-r border-line-soft bg-sidebar px-2.5 py-3.5"
    >
      <div className="flex flex-col gap-2.5">
        <div
          data-tauri-drag-region={dragRegion()}
          className="flex h-8 items-center gap-2 pl-2 text-[15px] font-medium text-ink"
        >
          <DogIcon size={22} />
          <span className="flex-1">Argos</span>
          {onCollapse && (
            <button
              type="button"
              aria-label="사이드바 접기"
              title="사이드바 접기 (⌘\)"
              onClick={onCollapse}
              className="inline-flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-text-3 transition-colors hover:bg-inset hover:text-ink"
            >
              <PanelLeftIcon />
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={() => setCommandBar(true)}
          className="flex h-9 cursor-pointer items-center gap-2 rounded-lg border border-line bg-card px-2.5 text-left text-[13.5px] text-meta transition-colors hover:border-step-3 hover:text-ink"
        >
          <span className="flex-1 truncate">검색·명령</span>
          <kbd className="font-sans text-[12px]">⌘K</kbd>
        </button>
      </div>
      <div className="flex flex-col">
        <Item to="/today" icon={<SunIcon />}>
          <span className="flex-1">오늘</span>
          {dueToday > 0 && (
            <span className="text-[12px] text-meta" title="오늘까지 마감">
              <Count value={dueToday} />
            </span>
          )}
        </Item>
        <Item to="/activity" icon={<ChartIcon />}>
          <span className="flex-1">활동/프로세스</span>
          {running > 0 && (
            <span className="tabular-nums text-[12px] text-meta">
              <Count value={running} />
            </span>
          )}
        </Item>
        <Item to="/review" icon={<CalendarCheckIcon />}>
          주간 회고
        </Item>
        <Item to="/approvals" icon={<ShieldIcon />}>
          <span className="flex-1">승인 대기</span>
          {pending > 0 && (
            <span className="tabular-nums text-[12px] text-danger">
              <Count value={pending} />
            </span>
          )}
        </Item>
        {/* A switch, not a page: open it is outlined, and the page stays marked. */}
        <BrowserSwitch
          className={(shown) =>
            `${row} cursor-pointer border-0 bg-transparent text-left hover:bg-inset ${shown ? "text-ink shadow-[inset_0_0_0_1px_var(--line)]" : "text-text-2"}`
          }
        >
          <span className="flex-1">브라우저</span>
        </BrowserSwitch>
      </div>
      <Group
        title="스페이스"
        action={
          <button
            type="button"
            aria-label="스페이스 추가"
            onClick={() => setAdding(true)}
            className={smallIcon}
          >
            <PlusIcon size={14} />
          </button>
        }
      >
        {/* System spaces (#today) open from 오늘 above. */}
        {spaces
          .filter((space) => space.kind !== "system")
          .map((space) => {
            const at = next.get(space.id);
            return (
              <Item key={space.id} to={`/s/${space.id}`}>
                <span className="text-hash">#</span>
                <span className="min-w-0 flex-1 truncate">{space.name}</span>
                {at && daysUntil(at, now) < 7 && (
                  <span
                    className={`shrink-0 text-[12px] ${at < now ? "text-danger" : "text-meta"}`}
                    title="가장 가까운 마감"
                  >
                    {at < now ? "지남" : formatDay(at, now)}
                  </span>
                )}
              </Item>
            );
          })}
      </Group>
      <Group
        title="봇"
        action={
          <button
            type="button"
            aria-label="봇 추가"
            onClick={() => setEditing(null)}
            className={smallIcon}
          >
            <PlusIcon size={14} />
          </button>
        }
      >
        {bots.length === 0 ? (
          <p className="m-0 px-2.5 text-[12px] text-meta">아직 봇이 없어요.</p>
        ) : (
          bots.map((bot) => (
            <div key={bot.id} className="group flex items-center">
              <button
                type="button"
                title={`@${bot.name}에게 말 걸기`}
                onClick={() => navigate(`/today?bot=${bot.id}`)}
                className={`${row} min-w-0 flex-1 cursor-pointer border-0 bg-transparent text-left text-text-2 hover:bg-inset`}
              >
                <span className="flex w-2.5 justify-center">
                  <BotDot
                    color={botColor(bots, bot.id)}
                    busy={busy.has(bot.id)}
                  />
                </span>
                <span className="truncate">{bot.display_name}</span>
                {busy.has(bot.id) && (
                  <span className="shrink-0 text-[12px] text-meta">
                    답하는 중
                  </span>
                )}
              </button>
              <button
                type="button"
                aria-label={`@${bot.name} 고치기`}
                onClick={() => setEditing(bot)}
                className={`${smallIcon} opacity-0 group-hover:opacity-100 focus-visible:opacity-100 max-md:opacity-100`}
              >
                <PencilIcon size={13} />
              </button>
            </div>
          ))
        )}
      </Group>
      <div className="mt-auto flex flex-col">
        <Item to="/settings" icon={<SettingsIcon />}>
          설정
        </Item>
      </div>
      <AddSpaceDialog open={adding} onClose={() => setAdding(false)} />
      <BotDialog
        open={editing !== undefined}
        bot={editing ?? undefined}
        onClose={() => setEditing(undefined)}
      />
    </nav>
  );
}
