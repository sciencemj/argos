import { useState } from "react";
import { Link } from "react-router";
import { type LmsDigest, useLmsDigest } from "./api";
import { fmt } from "./dates";
import { tr } from "./i18n";
import { Markdown } from "./markdown";
import { card } from "./ui";

const SHOWN_ITEMS = 4;

function stored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // private window or blocked storage: just show it
  }
}

function store(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // remembered for this view only
  }
}

const plural = (n: number) => `${n} item${n === 1 ? "" : "s"}`;

/** Which items the digest covers: the last week's, or (a quiet week) the latest ten. */
export function scope(d: LmsDigest): string {
  const total = d.items.length;
  const recent = d.recent_count ?? total;
  const days = d.days ?? 7;
  if (recent >= total)
    return tr(
      `최근 ${days}일 · ${total}개`,
      `Last ${days} days · ${plural(total)}`,
    );
  return tr(
    `최근 ${total}개 · ${days}일 내 ${recent}개`,
    `Latest ${plural(total)} · ${recent} in the last ${days} days`,
  );
}

/** What the banner shows: a new notice or a rewritten digest brings it back. */
const signature = (d: LmsDigest) =>
  `${d.generated_at ?? ""}|${d.items.map((i) => i.id).join(",")}`;

/** Top of a course's new-chat screen: the last week's LMS notices, materials and
 * assignments (a quiet week topped up with older ones to ten),
 * summarized in a few bullets (written in the background, so it shows at once). Hidden
 * when there is nothing recent; can be folded or dismissed until something changes. */
export function LmsDigestBanner({ channelId }: { channelId: string }) {
  const digest = useLmsDigest(channelId);
  const dismissKey = `argos.lmsDigest.dismissed.${channelId}`;
  const foldKey = "argos.lmsDigest.folded";
  const [dismissed, setDismissed] = useState(() => stored(dismissKey));
  const [folded, setFolded] = useState(() => stored(foldKey) === "1");
  const data = digest.data;
  if (!data || data.items.length === 0) return null;
  if (dismissed === signature(data)) return null;

  const bullets = data.digest
    ? data.digest.split("\n").map((line) => line.replace(/^- /, ""))
    : [];
  const status =
    data.state === "pending"
      ? data.digest
        ? tr("새 알림을 반영하는 중…", "Catching up with new notices…")
        : tr("요약하는 중…", "Summarizing…")
      : data.state === "off"
        ? tr(
            "AI 공지 요약이 꺼져 있어 목록만 보여요",
            "AI notice summaries are off: showing the list",
          )
        : data.state === "unavailable"
          ? tr(
              "요약 모델이 없어 목록만 보여요",
              "No summary model: showing the list",
            )
          : data.state === "failed"
            ? tr(
                "요약하지 못했어요. 잠시 뒤 다시 해요",
                "Could not summarize. Trying again later",
              )
            : null;

  return (
    <section
      aria-label={tr("최근 LMS 요약", "Recent LMS summary")}
      className={`${card} flex w-full flex-col gap-2.5 px-[18px] py-3.5`}
    >
      <div className="flex items-center gap-2">
        <span className="shrink-0 rounded-full bg-inset px-2 py-px text-[11px] font-medium text-text-2">
          LMS
        </span>
        <span className="shrink-0 text-[13.5px] font-medium whitespace-nowrap text-ink">
          {tr("최근 LMS 요약", "Recent LMS")}
        </span>
        <span className="min-w-0 truncate text-[12px] whitespace-nowrap text-meta">
          {scope(data)}
        </span>
        <span className="grow" />
        <button
          type="button"
          className="shrink-0 cursor-pointer rounded-full px-2 py-0.5 text-[12px] whitespace-nowrap text-text-3 hover:text-ink"
          aria-expanded={!folded}
          onClick={() => {
            setFolded(!folded);
            store(foldKey, folded ? null : "1");
          }}
        >
          {folded ? tr("펼치기", "Show") : tr("접기", "Hide")}
        </button>
        <button
          type="button"
          aria-label={tr("요약 닫기", "Dismiss summary")}
          className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-full text-text-3 hover:bg-inset hover:text-ink"
          onClick={() => {
            const value = signature(data);
            setDismissed(value);
            store(dismissKey, value);
          }}
        >
          ×
        </button>
      </div>
      {!folded && (
        <>
          {bullets.length > 0 ? (
            <ul className="m-0 flex list-disc flex-col gap-1 pl-5 text-[13.5px] text-text">
              {bullets.map((line) => (
                <li key={line} className="select-text">
                  <Markdown text={line} />
                </li>
              ))}
            </ul>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[13px]">
              {data.items.slice(0, SHOWN_ITEMS).map((item) => (
                <li key={item.id} className="flex items-baseline gap-2">
                  <span className="shrink-0 text-[11.5px] text-meta">
                    {item.label}
                  </span>
                  {item.url ? (
                    <a
                      href={item.url}
                      target="_blank"
                      rel="noreferrer"
                      className="min-w-0 truncate text-text hover:underline"
                    >
                      {item.title}
                    </a>
                  ) : (
                    <span className="min-w-0 truncate text-text">
                      {item.title}
                    </span>
                  )}
                  <span className="shrink-0 font-mono text-[11.5px] text-meta">
                    {item.due_at
                      ? `${tr("마감", "due")} ${fmt(item.due_at, "M/d")}`
                      : fmt(item.date, "M/d")}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <div className="flex items-center gap-3 text-[12px]">
            {status && <span className="text-meta">{status}</span>}
            <span className="grow" />
            <Link
              to={`/c/${channelId}/feed`}
              className="text-text-3 hover:text-ink"
            >
              {tr("전체 알림 보기", "See all notices")}
            </Link>
          </div>
        </>
      )}
    </section>
  );
}
