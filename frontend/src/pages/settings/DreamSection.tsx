import { useDreamConfig, useSaveDreamConfig } from "../../api";
import { card, ErrorText, label, SelectMenu } from "../../ui";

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
      <h2 id="dream" className="m-0 text-[15px] font-medium text-ink">
        오늘 컴패니언
      </h2>
      <p className="m-0 text-[12.5px] text-meta">
        Argos가 할 일·일정·기억을 살펴 &lsquo;같이 정할 일&rsquo;을 제안해요. 이
        Mac이나 내 네트워크의 모델만 쓰고, 클라우드로는 보내지 않아요.
      </p>
      <div className="flex max-w-[260px] flex-col gap-1">
        <span className={label}>자동 제안 주기</span>
        <SelectMenu
          label="자동 제안 주기"
          value={
            (INTERVALS as readonly string[]).includes(value) ? value : undefined
          }
          placeholder={`${value}시간마다`}
          onChange={(v) => save.mutate(Number(v))}
          options={INTERVALS.map((v) => ({
            value: v,
            label: v === "0" ? "끄기" : `${v}시간마다`,
          }))}
        />
      </div>
      <ErrorText error={save.error} />
    </section>
  );
}
