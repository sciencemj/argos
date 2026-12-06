import { useApprovals, useSpaces } from "../api";
import { ApprovalCard } from "../chat";
import { card, Empty, formatTime } from "../ui";

/** Tool calls waiting for the user's yes or no, newest first. */
export function ApprovalsPage() {
  const { data: approvals = [], isPending } = useApprovals();
  const { data: spaces = [] } = useSpaces();
  const name = (id: unknown) => spaces.find((s) => s.id === id)?.name;
  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-10 py-10 max-md:px-4 max-md:py-6">
      <h1 className="m-0 text-[28px] font-light tracking-[-0.02em] text-ink">
        승인 대기
      </h1>
      {approvals.length === 0 ? (
        <section className={`${card} p-5`}>
          <Empty>{isPending ? "불러오는 중…" : "승인할 요청이 없어요."}</Empty>
        </section>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-3 p-0">
          {approvals.map((approval) => {
            const space = name(
              (approval.payload_json as { space_id?: string }).space_id,
            );
            return (
              <li
                key={approval.id}
                className={`${card} flex flex-col gap-2 p-5`}
              >
                <span className="font-mono text-[11.5px] text-meta">
                  {space ? `#${space} · ` : ""}
                  {formatTime(approval.created_at)}
                </span>
                <ApprovalCard approval={approval} />
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
