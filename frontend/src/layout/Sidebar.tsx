import { type ReactNode, useState } from "react";
import { NavLink, useNavigate } from "react-router";
import { type Bot, useApprovals, useBots, useJobs, useSpaces } from "../api";
import { BotDialog } from "../botDialog";
import { setCommandBar } from "../commandBar";
import {
  CalendarCheckIcon,
  ChartIcon,
  PanelLeftIcon,
  PencilIcon,
  PlusIcon,
  SettingsIcon,
  ShieldIcon,
  SunIcon,
} from "../icons";
import { AddSpaceDialog } from "../spaceDialogs";
import { Count } from "../ui";

const row =
  "flex h-[34px] items-center gap-2 rounded-lg px-2.5 text-[13.5px] break-keep";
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
      <h2 className="m-0 flex h-7 items-center justify-between px-2.5 text-[11px] font-normal text-meta">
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
  return (
    <nav
      aria-label="사이드바"
      className="flex h-full min-h-0 flex-col gap-5 overflow-y-auto border-r border-line-soft bg-sidebar px-2.5 py-3.5"
    >
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={() => setCommandBar(true)}
          className="flex h-9 min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-full border border-line bg-card px-3 text-left text-[13px] text-meta hover:text-ink"
        >
          <span className="flex-1 truncate">검색·명령</span>
          <kbd className="font-mono text-[11px]">⌘K</kbd>
        </button>
        {onCollapse && (
          <button
            type="button"
            aria-label="사이드바 접기"
            title="사이드바 접기 (⌘\)"
            onClick={onCollapse}
            className="inline-flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full text-text-3 hover:bg-inset hover:text-ink"
          >
            <PanelLeftIcon />
          </button>
        )}
      </div>
      <div className="flex flex-col">
        <Item to="/today" icon={<SunIcon />}>
          오늘
        </Item>
        <Item to="/activity" icon={<ChartIcon />}>
          <span className="flex-1">활동/프로세스</span>
          {running > 0 && (
            <span className="font-mono text-[11.5px] text-meta">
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
            <span className="font-mono text-[11.5px] text-danger">
              <Count value={pending} />
            </span>
          )}
        </Item>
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
          .map((space) => (
            <Item key={space.id} to={`/s/${space.id}`}>
              <span className="text-hash">#</span>
              <span className="truncate">{space.name}</span>
            </Item>
          ))}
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
          <p className="m-0 px-2.5 text-[12.5px] text-meta">
            아직 봇이 없어요.
          </p>
        ) : (
          bots.map((bot) => (
            <div key={bot.id} className="group flex items-center">
              <button
                type="button"
                title={`@${bot.name}에게 말 걸기`}
                onClick={() => navigate(`/today?bot=${bot.id}`)}
                className={`${row} min-w-0 flex-1 cursor-pointer border-0 bg-transparent text-left text-text-2 hover:bg-inset`}
              >
                <span className="text-hash">@</span>
                <span className="truncate">{bot.display_name}</span>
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
