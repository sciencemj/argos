import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import type { CalendarEvent, Task } from "./api";
import { t } from "./i18n";
import { formatClock } from "./when";

const HOUR = 3_600_000;
const LANE = 26;
/** Narrower than this, labels would pile up: the ribbon goes bare and a list says it. */
const NARROW = 520;

type Item = {
  id: string;
  to: string;
  title: string;
  when: string;
  start: number; // hours since midnight
  end?: number; // a due time has none
  past: boolean;
};

// Hangul takes a full em at 12px, the rest a little over half; a label ends with "…" at 200.
const labelWidth = (text: string) =>
  Math.min(
    200,
    [...text].reduce((sum, c) => sum + (c > "ᄀ" ? 11.5 : 7), 10),
  );

/** Stacks labels (in time order) like stairs down to the right: each one sits above
 * every later label it would touch, so no label is crossed by another's line. */
export function lanes(spans: [left: number, width: number][]): number[] {
  const out: number[] = [];
  for (let i = spans.length - 1; i >= 0; i--) {
    const right = spans[i][0] + spans[i][1] + 8;
    out[i] = 0;
    for (let j = i + 1; j < spans.length; j++)
      if (spans[j][0] < right) out[i] = Math.max(out[i], out[j] + 1);
  }
  return out;
}

let drawn = false; // the day draws itself once per visit to the app, not on every return

/** The day on one line: timed events as bars, today's due times as marks, and now. */
export function DayRibbon({
  events,
  tasks,
  now,
}: {
  events: CalendarEvent[];
  tasks: Task[];
  now: Date;
}) {
  const root = useRef<HTMLElement>(null);
  const [width, setWidth] = useState(760);
  const [first] = useState(!drawn);
  useEffect(() => {
    drawn = true;
    const el = root.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const midnight = new Date(now);
  midnight.setHours(0, 0, 0, 0);
  const hour = (at: Date) =>
    Math.min(24, Math.max(0, (at.getTime() - midnight.getTime()) / HOUR));
  const items: Item[] = [
    ...events.flatMap((e) => {
      if (!e.starts_at) return [];
      const start = new Date(e.starts_at);
      const end = new Date(e.ends_at ?? start.getTime() + HOUR);
      return {
        id: `${e.id}-${e.starts_at}`,
        to: `/s/${e.space_id}?tab=events`,
        title: e.title,
        when: formatClock(start),
        start: hour(start),
        end: hour(end),
        past: end <= now,
      };
    }),
    ...tasks.flatMap((task) =>
      task.due_at
        ? {
            id: task.id,
            to: `/s/${task.space_id}?tab=tasks`,
            title: task.title,
            when: t(
              `${formatClock(new Date(task.due_at))} 마감`,
              `Due ${formatClock(new Date(task.due_at))}`,
            ),
            start: hour(new Date(task.due_at)),
            past: task.status === "done",
          }
        : [],
    ),
  ].sort((a, b) => a.start - b.start);
  if (items.length === 0) return null;

  const from = Math.min(8, Math.floor(items[0].start), Math.floor(hour(now)));
  const x = (h: number) => ((h - from) / (24 - from)) * width;
  const spans = items.map((item): [number, number] => {
    const w = labelWidth(`${item.when} ${item.title}`);
    return [Math.max(0, Math.min(x(item.start), width - w)), w];
  });
  const lane = lanes(spans);
  const narrow = width < NARROW;
  const top = narrow ? 0 : (Math.max(...lane) + 1) * LANE;
  const hours = [8, 12, 16, 20, 24].filter((h) => h >= from);
  if (from < 8) hours.unshift(from);

  return (
    <section
      ref={root}
      aria-label={t("하루 띠", "Day timeline")}
      className={first ? "day-in" : undefined}
    >
      <ol
        className="relative m-0 list-none p-0"
        style={{ height: narrow ? undefined : top + 34 }}
      >
        {narrow
          ? // Due tasks are listed right below the ribbon already.
            items
              .filter((item) => item.end !== undefined)
              .map((item) => (
                <li key={item.id}>
                  <Link
                    to={item.to}
                    className={`flex min-h-9 items-center gap-3 text-[13.5px] ${item.past ? "text-meta" : "text-text"}`}
                  >
                    <span className="w-20 shrink-0 text-[12px] text-meta tabular-nums">
                      {item.when}
                    </span>
                    <span className="truncate">{item.title}</span>
                  </Link>
                </li>
              ))
          : items.map((item, i) => {
              const [left, w] = spans[i];
              const y = top - (lane[i] + 1) * LANE;
              return (
                <li key={item.id} className="group">
                  <Link
                    to={item.to}
                    title={`${item.when} ${item.title}`}
                    className={`absolute flex h-5 items-center gap-1.5 before:absolute before:inset-x-0 before:-inset-y-[3px] before:content-[''] text-[12px] whitespace-nowrap transition-colors duration-150 hover:text-ink ${item.past ? "text-meta" : "text-text"}`}
                    style={{ left, top: y, maxWidth: w }}
                  >
                    <span className="shrink-0 text-meta tabular-nums">
                      {item.when}
                    </span>
                    <span className="truncate">{item.title}</span>
                  </Link>
                  {/* From the label down to its place on the line. */}
                  <span
                    aria-hidden="true"
                    className="absolute w-px bg-line"
                    style={{
                      left: x(item.start),
                      top: y + 20,
                      height: top - y - 18,
                    }}
                  />
                </li>
              );
            })}
        <li
          aria-hidden="true"
          className={`${narrow ? "relative mt-3" : "absolute inset-x-0"} h-8`}
          style={narrow ? undefined : { top }}
        >
          <span className="absolute inset-x-0 top-0.5 h-1.5 rounded-full bg-inset" />
          {items.map((item) =>
            item.end === undefined ? (
              <span
                key={item.id}
                className={`absolute top-0 size-2.5 -translate-x-1/2 rounded-full border-2 bg-page ${item.past ? "border-step-2" : "border-step-4"}`}
                style={{ left: Math.min(width - 5, x(item.start)) }}
              />
            ) : (
              <span
                key={item.id}
                className={`absolute top-0.5 h-1.5 rounded-full ${item.past ? "bg-step-2" : "bg-step-4"}`}
                style={{
                  left: x(item.start),
                  width: Math.max(6, x(item.end) - x(item.start)),
                }}
              />
            ),
          )}
          <span
            className="absolute -top-1 h-[18px] w-0.5 rounded-full bg-ink transition-[left] duration-700 ease-out"
            style={{ left: Math.min(width - 2, x(hour(now))) }}
          />
          {hours.map((h) => (
            <span
              key={h}
              className={`absolute top-[15px] text-[12px] text-meta tabular-nums ${h === 24 ? "-translate-x-full" : h === from ? "" : "-translate-x-1/2"}`}
              style={{ left: x(h) }}
            >
              {h}
            </span>
          ))}
        </li>
      </ol>
    </section>
  );
}
