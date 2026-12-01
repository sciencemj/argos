import { ModelChooser } from "../composerBar";
import { tr } from "../i18n";
import { card } from "../ui";

/** Settings → 기본 채팅 모델 (v0.2): what a chat message with no @mention runs on.
 * Not an agent: agents are only called with @, each on its own model. The chooser is
 * the composer's model picker (one place to pick, the same list and rules). */
export function ChatModelSection() {
  return (
    <section
      aria-label={tr("기본 채팅 모델", "Default chat model")}
      className={`${card} flex w-full flex-col gap-4 p-6`}
    >
      <h2 className="m-0 text-[20px] font-light tracking-[-0.02em] text-ink">
        {tr("기본 채팅 모델", "Default chat model")}
      </h2>
      <p className="m-0 text-[13px] leading-relaxed text-text-3">
        {tr(
          "앱 전체 설정이에요. 에이전트를 부르지 않은 모든 채팅은 이 모델이 Argos 도구와 메인 기억으로 답해요. 에이전트는 @이름으로 부르면 자기 모델과 기억을 써요. 입력창의 모델 선택도 같은 설정을 바꿔요.",
          "An app-wide setting: every chat that calls no agent is answered by this model with Argos's tools and main memory. An agent called with @name uses its own model and memory. The composer's model picker changes this same setting.",
        )}
      </p>
      <div className="overflow-hidden rounded-2xl border border-line-soft">
        <ModelChooser />
      </div>
    </section>
  );
}
