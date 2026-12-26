import { useMemoryConfig, useSaveMemoryConfig } from "../../api";
import { card, ErrorText, SectionTitle } from "../../ui";

/** Whether a memory an agent saves on its own waits for 확인. */
export function MemorySection() {
  const { data } = useMemoryConfig();
  const save = useSaveMemoryConfig();
  return (
    <section
      className={`${card} flex flex-col gap-3 p-5`}
      aria-labelledby="memory"
    >
      <SectionTitle
        id="memory"
        title="기억"
        hint="에이전트가 대화에서 알게 된 것을 기억에 저장해요. 스페이스의 기억 탭에서 고치거나 지울 수 있어요."
      />
      {data && (
        <label className="flex items-start gap-2 text-[13.5px] text-ink">
          <input
            type="checkbox"
            className="mt-0.5 size-4 shrink-0 accent-[var(--cta)]"
            checked={data.ask_first ?? false}
            disabled={save.isPending}
            onChange={(e) => save.mutate({ ask_first: e.target.checked })}
          />
          <span className="flex flex-col">
            저장하기 전에 묻기
            <span className="text-[12px] text-meta">
              부탁하지 않은 기억은 내가 확인해야 쓰여요. 끄면 바로 쓰여요.
            </span>
          </span>
        </label>
      )}
      <ErrorText error={save.error} />
    </section>
  );
}
