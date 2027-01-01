import { useApprovals, useSpaces } from "../api";
import { ApprovalCard } from "../chat";
import { t } from "../i18n";
import { Empty, PageHeader, page, usePageName } from "../ui";
import { formatWhen } from "../when";

/** Tool calls waiting for the user's yes or no, newest first. */
export function ApprovalsPage() {
  usePageName(t("승인 대기", "Approvals"));
  const { data: approvals = [], isPending } = useApprovals();
  const { data: spaces = [] } = useSpaces();
  const name = (id: unknown) => spaces.find((s) => s.id === id)?.name;
  return (
    <div className={`${page} gap-6 pb-10`}>
      <PageHeader title={t("승인 대기", "Approvals")} />
      {approvals.length === 0 ? (
        <Empty>
          {isPending
            ? t("불러오는 중…", "Loading…")
            : t("승인할 요청이 없어요.", "Nothing to approve.")}
        </Empty>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-3 p-0">
          {approvals.map((approval) => {
            const space = name(
              (approval.payload_json as { space_id?: string }).space_id,
            );
            return (
              <li
                key={approval.id}
                className="rise-in flex flex-col gap-2 rounded-2xl border border-line-soft bg-card p-5"
              >
                <span className="tabular-nums text-[12px] text-meta">
                  {space ? `#${space} ` : ""}
                  {formatWhen(approval.created_at)}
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
