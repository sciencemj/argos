import { card, Empty } from "../ui";

/** Today companion: briefing, suggestions and the #today chat arrive in Phase 2. */
export function TodayPage() {
  return (
    <div className="mx-auto flex w-full max-w-[920px] flex-col gap-6 px-10 py-10 max-md:px-4 max-md:py-6">
      <h1 className="m-0 text-[clamp(27px,3.3vw,38px)] leading-[1.28] font-light tracking-[-0.03em] text-balance text-ink">
        오늘
      </h1>
      <section
        className={`${card} rounded-[28px] px-8 pt-[26px] pb-[22px] max-md:rounded-3xl max-md:px-[18px]`}
      >
        <Empty>브리핑과 제안은 오늘 컴패니언이 준비되면 여기에 나타나요.</Empty>
      </section>
    </div>
  );
}
