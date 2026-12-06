import { useParams } from "react-router";
import { useEvents, useSpaces, useTasks } from "../api";
import { SpaceChat } from "../chat";
import { Chip, card, Empty, formatTime } from "../ui";

const STATUS_LABEL = {
  todo: "대기",
  in_progress: "진행",
  review: "검토",
  done: "완료",
} as const;

export function SpacePage() {
  const { spaceId = "" } = useParams();
  const { data: spaces, isPending } = useSpaces();
  const { data: tasks = [] } = useTasks(spaceId);
  const { data: events = [] } = useEvents(spaceId);
  const space = spaces?.find((s) => s.id === spaceId);

  if (!space)
    return (
      <div className="mx-auto max-w-[960px] px-10 py-10 max-md:px-4">
        <Empty>
          {isPending ? "불러오는 중…" : "이 영역을 찾을 수 없어요."}
        </Empty>
      </div>
    );

  return (
    <div className="mx-auto flex w-full max-w-[960px] flex-col gap-6 px-10 py-10 max-md:px-4 max-md:py-6">
      <h1 className="m-0 text-[28px] font-light tracking-[-0.02em] text-ink">
        <span className="text-hash">#</span> {space.name}
      </h1>
      <SpaceChat space={space} />
      <section className={`${card} flex flex-col gap-3 p-5`}>
        <h2 className="m-0 text-[15px] font-medium text-ink">할 일</h2>
        {tasks.length === 0 ? (
          <Empty>아직 할 일이 없어요.</Empty>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {tasks.map((task) => (
              <li
                key={task.id}
                className="flex items-center gap-2 text-[13.5px]"
              >
                <Chip>{STATUS_LABEL[task.status]}</Chip>
                <span className="truncate">{task.title}</span>
                {task.due_at && (
                  <span className="ml-auto font-mono text-[11.5px] text-meta">
                    {formatTime(task.due_at)}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className={`${card} flex flex-col gap-3 p-5`}>
        <h2 className="m-0 text-[15px] font-medium text-ink">일정</h2>
        {events.length === 0 ? (
          <Empty>아직 일정이 없어요.</Empty>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {events.map((event) => (
              <li
                key={event.id}
                className="flex items-center gap-2 text-[13.5px]"
              >
                <span className="truncate">{event.title}</span>
                <span className="ml-auto font-mono text-[11.5px] text-meta">
                  {event.starts_at
                    ? formatTime(event.starts_at)
                    : event.start_date}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
