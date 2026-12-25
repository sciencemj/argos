import { useDreamConfig, useSaveDreamConfig } from "../../api";
import { t } from "../../i18n";
import { card, ErrorText, label, SectionTitle, SelectMenu } from "../../ui";

const INTERVALS = ["0", "3", "6", "12", "24"] as const;

/** How often background Dreaming runs (local models only). */
export function DreamSection() {
  const { data } = useDreamConfig();
  const save = useSaveDreamConfig();
  const value = String(data?.interval_hours ?? 0);
  return (
    <section
      className={`${card} flex flex-col gap-3 p-5`}
      aria-labelledby="dream"
    >
      <SectionTitle
        id="dream"
        title={t("오늘 컴패니언", "Today companion")}
        hint={t(
          "Argos가 할 일·일정·기억을 살펴 ‘같이 정할 일’을 제안해요. 이 Mac이나 내 네트워크의 모델만 쓰고, 클라우드로는 보내지 않아요.",
          "Argos looks through your tasks, events and memories and suggests items for “To decide together”. It only uses models on this Mac or your network and sends nothing to the cloud.",
        )}
      />
      <div className="flex max-w-[260px] flex-col gap-1">
        <span className={label}>
          {t("자동 제안 주기", "Automatic suggestions")}
        </span>
        <SelectMenu
          label={t("자동 제안 주기", "Automatic suggestions")}
          value={
            (INTERVALS as readonly string[]).includes(value) ? value : undefined
          }
          placeholder={t(`${value}시간마다`, `Every ${value} hours`)}
          onChange={(v) => save.mutate(Number(v))}
          options={INTERVALS.map((v) => ({
            value: v,
            label:
              v === "0"
                ? t("끄기", "Off")
                : t(`${v}시간마다`, `Every ${v} hours`),
          }))}
        />
      </div>
      <ErrorText error={save.error} />
    </section>
  );
}
