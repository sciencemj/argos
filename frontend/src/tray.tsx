import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useState,
} from "react";
import { t } from "./i18n";
import { ChevronLeftIcon, ChevronRightIcon } from "./icons";
import { AutoHeight } from "./motion";
import { btn } from "./ui";

/** Something that waits for the user, shown above the composer. */
export type Ask = {
  id: string;
  /** The agent turn that asked: while it runs, its request shows in the conversation. */
  runId?: string | null;
  card: ReactNode;
};

/** A question the composer is answering instead of starting a new message. */
export type Answering = {
  id: string;
  /** "튜터의 질문": what the composer says it answers. */
  to: string;
  send: (text: string) => Promise<unknown>;
};

/** Set inside a conversation: its composer takes typed answers, so a card needs no field
 * of its own. Elsewhere (승인 대기, 주간 회고) it is null and the card shows one. */
export const AnswerContext = createContext<
  ((answering: Answering | null) => void) | null
>(null);
export const useAnswerInComposer = () => useContext(AnswerContext);

/** What waits for a decision, one at a time, on the composer's own surface. "나중에"
 * folds it to a line; the arrows look at the others without answering. */
export function DecisionTray({ asks }: { asks: Ask[] }) {
  const [at, setAt] = useState(0);
  const [folded, setFolded] = useState(false);
  const index = Math.min(at, asks.length - 1);
  useEffect(() => {
    if (index >= 0 && index !== at) setAt(index);
  }, [index, at]);
  const ask = asks[index];
  return (
    <AutoHeight>
      {ask && (
        <section
          aria-label={t("같이 정할 일", "To decide together")}
          className="relative border-b border-line-soft"
        >
          {folded ? (
            <button
              type="button"
              aria-expanded={false}
              className="rise-in flex h-10 w-full cursor-pointer items-center justify-between px-4 text-[12px] text-text-2 hover:text-ink"
              onClick={() => setFolded(false)}
            >
              <span>
                {t(
                  `정할 일이 ${asks.length}개 있어요`,
                  asks.length === 1
                    ? "1 thing to decide"
                    : `${asks.length} things to decide`,
                )}
              </span>
              <span>{t("펼치기", "Show")}</span>
            </button>
          ) : (
            <>
              <div className="absolute top-2.5 right-2 z-10 flex items-center text-[12px] text-meta">
                {asks.length > 1 && (
                  <>
                    <button
                      type="button"
                      aria-label={t("이전 정할 일", "Previous decision")}
                      className={btn.icon}
                      disabled={index === 0}
                      onClick={() => setAt(index - 1)}
                    >
                      <ChevronLeftIcon size={14} />
                    </button>
                    <span className="tabular-nums">
                      {index + 1}/{asks.length}
                    </span>
                    <button
                      type="button"
                      aria-label={t("다음 정할 일", "Next decision")}
                      className={btn.icon}
                      disabled={index === asks.length - 1}
                      onClick={() => setAt(index + 1)}
                    >
                      <ChevronRightIcon size={14} />
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className="h-8 cursor-pointer rounded-lg px-2 transition-colors hover:text-ink"
                  onClick={() => setFolded(true)}
                >
                  {t("나중에", "Later")}
                </button>
              </div>
              <div
                key={ask.id}
                className="rise-in max-h-[40vh] overflow-y-auto px-4 pt-3.5 pb-4"
              >
                {ask.card}
              </div>
            </>
          )}
        </section>
      )}
    </AutoHeight>
  );
}
