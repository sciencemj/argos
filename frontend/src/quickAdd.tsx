import { type FormEvent, useEffect, useRef, useState } from "react";
import {
  useCommandPreview,
  useCreateEvent,
  useCreateTask,
  useRunCommand,
} from "./api";
import { CalendarCheckIcon, CloseIcon, PlusIcon } from "./icons";
import { AutoHeight } from "./motion";
import { btn, ErrorText, field } from "./ui";

const inline = field.replace("w-full ", "");

// The words the server's /task and /event read (backend command.py), whole words only.
// This one just decides whether to ask it.
const WHEN =
  /(?<!\S)(\d{4}-\d{2}-\d{2}|\d{1,2}\/\d{1,2}|오늘|내일|모레|\d{1,2}:\d{2}(\s*[-~]\s*\d{1,2}:\d{2})?)(까지|에)?(?!\S)/;

/** "2026-12-07" + "14:00" in the viewer's timezone, as an ISO time with offset. */
const localIso = (day: string, time: string) =>
  new Date(`${day}T${time}`).toISOString();

function nextDay(day: string): string {
  const d = new Date(`${day}T12:00:00`);
  d.setDate(d.getDate() + 1);
  return d.toLocaleDateString("sv-SE"); // YYYY-MM-DD
}

const TEXT = {
  task: {
    name: "새 할 일",
    hint: "새 할 일. ‘내일 18:00까지’처럼 적으면 마감이 돼요",
    day: "마감 날짜",
    start: "마감 시각",
  },
  event: {
    name: "새 일정",
    hint: "새 일정. 예: 발표 12/24 14:00-15:00",
    day: "일정 날짜",
    start: "시작 시각",
  },
} as const;

/** One line to add a task or an event. A date in the text is read as you type and shown
 * before anything is saved; × keeps the words as they are. The calendar button opens
 * plain date fields. */
export function QuickAdd({
  kind,
  spaceId,
}: {
  kind: "task" | "event";
  spaceId: string;
}) {
  const text = TEXT[kind];
  const createTask = useCreateTask();
  const createEvent = useCreateEvent();
  const command = useRunCommand();
  const input = useRef<HTMLInputElement>(null);
  const dayInput = useRef<HTMLInputElement>(null);
  const [title, setTitle] = useState("");
  const [literal, setLiteral] = useState(false); // the date words are just words
  const [picking, setPicking] = useState(false);
  const [day, setDay] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [error, setError] = useState<Error>();

  const typed = title.trim();
  const reads = !literal && !day && WHEN.test(typed);
  const [settled, setSettled] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setSettled(reads ? typed : ""), 180);
    return () => clearTimeout(timer);
  }, [reads, typed]);
  const preview = useCommandPreview(settled && `/${kind} ${settled}`, spaceId);
  // "할 일 만들기 · 보고서 · 12월 24일 18:00 마감": the last part is the time it read.
  const when =
    reads && settled && !preview.error
      ? preview.data?.action?.split(" · ").slice(2).at(-1)
      : undefined;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!typed) return;
    if (kind === "event" && !day && !reads) {
      // An event needs a day: open the fields instead of refusing.
      setPicking(true);
      setTimeout(() => dayInput.current?.focus());
      return;
    }
    setError(undefined);
    setTitle("");
    setLiteral(false);
    input.current?.focus();
    const base = { space_id: spaceId, title: typed };
    try {
      if (reads)
        await command.mutateAsync({ text: `/${kind} ${typed}`, spaceId });
      else if (kind === "task")
        await createTask.mutateAsync({
          ...base,
          due_at: day ? localIso(day, start || "23:59") : null,
        });
      else
        await createEvent.mutateAsync(
          start
            ? {
                ...base,
                starts_at: localIso(day, start),
                ends_at: end ? localIso(day, end) : null,
              }
            : { ...base, start_date: day, end_date: nextDay(day) },
        );
      setPicking(false);
      setDay("");
      setStart("");
      setEnd("");
    } catch (failed) {
      setError(failed as Error);
      setTitle((now) => now || typed);
    }
  };

  return (
    <form
      onSubmit={submit}
      className="flex flex-col rounded-xl border border-line-soft bg-card transition-[border-color] duration-150 focus-within:border-step-3"
    >
      <div className="flex min-h-12 items-center gap-1.5 pr-1.5 pl-3.5">
        <span className="shrink-0 text-meta">
          <PlusIcon size={16} />
        </span>
        <input
          ref={input}
          aria-label={text.name}
          className="h-11 min-w-0 flex-1 bg-transparent px-1.5 text-[15px] text-ellipsis text-text outline-none placeholder:text-meta"
          placeholder={text.hint}
          value={title}
          onChange={(e) => {
            setTitle(e.target.value);
            if (!e.target.value) setLiteral(false);
          }}
        />
        {when && (
          <span className="pop-in inline-flex h-7 shrink-0 items-center gap-0.5 rounded-lg bg-inset pr-0.5 pl-2.5 text-[12px] whitespace-nowrap text-ink tabular-nums">
            {when}
            <button
              type="button"
              aria-label="날짜로 읽지 않기"
              title="날짜로 읽지 않기"
              className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-text-3 hover:text-ink"
              onClick={() => {
                setLiteral(true);
                input.current?.focus();
              }}
            >
              <CloseIcon size={12} />
            </button>
          </span>
        )}
        <button
          type="button"
          aria-label="날짜 직접 고르기"
          title="날짜 직접 고르기"
          aria-expanded={picking}
          className={btn.icon}
          onClick={() => setPicking(!picking)}
        >
          <CalendarCheckIcon size={16} />
        </button>
        <button
          type="submit"
          className={`${btn.cta} rounded-lg px-3.5`}
          disabled={!typed}
        >
          추가
        </button>
      </div>
      <AutoHeight>
        {picking && (
          <div className="flex flex-wrap items-center gap-3 px-4 pb-3">
            <input
              ref={dayInput}
              type="date"
              aria-label={text.day}
              className={`${inline} w-[140px] text-[13.5px]`}
              value={day}
              onChange={(e) => setDay(e.target.value)}
            />
            <input
              type="time"
              aria-label={text.start}
              className={`${inline} w-[104px] text-[13.5px]`}
              value={start}
              onChange={(e) => setStart(e.target.value)}
            />
            {kind === "event" && (
              <>
                <input
                  type="time"
                  aria-label="끝 시각"
                  className={`${inline} w-[104px] text-[13.5px]`}
                  value={end}
                  disabled={!start}
                  onChange={(e) => setEnd(e.target.value)}
                />
                <span className="text-[12px] text-meta">
                  시각을 비우면 종일이에요
                </span>
              </>
            )}
          </div>
        )}
      </AutoHeight>
      {error && (
        <div className="px-4 pb-3">
          <ErrorText error={error} />
        </div>
      )}
    </form>
  );
}
