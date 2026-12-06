import { type ReactNode, useState } from "react";
import { NavLink } from "react-router";
import { type Bot, useApprovals, useBots, useJobs, useSpaces } from "../api";
import { BotDialog } from "../botDialog";
import { setCommandBar } from "../commandBar";
import { ChartIcon, PlusIcon, ShieldIcon, SunIcon } from "../icons";

const row =
  "flex h-[34px] items-center gap-2 rounded-lg px-2.5 text-[13.5px] break-keep";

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

/** 256px sidebar: system views, spaces, bots. */
export function Sidebar() {
  const { data: spaces = [] } = useSpaces();
  const { data: jobs = [] } = useJobs();
  const { data: approvals = [] } = useApprovals();
  const { data: bots = [] } = useBots();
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
      className="flex min-h-0 flex-col gap-5 overflow-y-auto border-r border-line-soft bg-sidebar px-2.5 py-3.5"
    >
      <button
        type="button"
        onClick={() => setCommandBar(true)}
        className="flex h-9 cursor-pointer items-center gap-2 rounded-full border border-line bg-card px-3 text-left text-[13px] text-meta hover:text-ink"
      >
        <span className="flex-1">검색·명령</span>
        <kbd className="font-mono text-[11px]">⌘K</kbd>
      </button>
      <div className="flex flex-col">
        <Item to="/today" icon={<SunIcon />}>
          오늘
        </Item>
        <Item to="/activity" icon={<ChartIcon />}>
          <span className="flex-1">활동/프로세스</span>
          {running > 0 && (
            <span className="font-mono text-[11.5px] text-meta">{running}</span>
          )}
        </Item>
        <Item to="/approvals" icon={<ShieldIcon />}>
          <span className="flex-1">승인 대기</span>
          {pending > 0 && (
            <span className="font-mono text-[11.5px] text-danger">
              {pending}
            </span>
          )}
        </Item>
      </div>
      <Group title="스페이스">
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
            className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-text-3 hover:bg-inset hover:text-ink"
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
            <button
              key={bot.id}
              type="button"
              title={`@${bot.name} 고치기`}
              onClick={() => setEditing(bot)}
              className={`${row} cursor-pointer border-0 bg-transparent text-left text-text-2 hover:bg-inset`}
            >
              <span className="text-hash">@</span>
              <span className="truncate">{bot.display_name}</span>
            </button>
          ))
        )}
      </Group>
      <BotDialog
        open={editing !== undefined}
        bot={editing ?? undefined}
        onClose={() => setEditing(undefined)}
      />
    </nav>
  );
}
