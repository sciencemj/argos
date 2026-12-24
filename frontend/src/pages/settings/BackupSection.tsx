import { useBackupKeep, useBackupNow, useBackups } from "../../api";
import {
  btn,
  card,
  Empty,
  ErrorText,
  formatTime,
  label,
  SectionTitle,
  SelectMenu,
} from "../../ui";

const KEEP = ["3", "7", "14", "30", "60"] as const;
const size = (bytes: number) =>
  bytes < 1e6
    ? `${Math.max(1, Math.round(bytes / 1e3))} KB`
    : `${(bytes / 1e6).toFixed(1)} MB`;

/** Daily copies of the database in the data folder; the newest N are kept. */
export function BackupSection() {
  const { data } = useBackups();
  const now = useBackupNow();
  const keep = useBackupKeep();
  const value = String(data?.keep ?? 14);
  const backups = [...(data?.backups ?? [])].reverse();
  return (
    <section
      className={`${card} flex flex-col gap-3 p-5`}
      aria-labelledby="backups"
    >
      <SectionTitle
        id="backups"
        title="백업"
        action={
          <button
            type="button"
            className={btn.outline}
            disabled={now.isPending}
            onClick={() => now.mutate()}
          >
            {now.isPending ? "백업하는 중…" : "지금 백업"}
          </button>
        }
        hint={
          <>
            {data?.interval_hours ?? 24}시간마다 데이터 폴더의 backups에
            데이터베이스를 복사해요.
          </>
        }
      />
      <div className="flex max-w-[260px] flex-col gap-1">
        <span className={label}>남길 백업 수</span>
        <SelectMenu
          label="남길 백업 수"
          value={
            (KEEP as readonly string[]).includes(value) ? value : undefined
          }
          placeholder={`${value}개`}
          onChange={(v) => keep.mutate(Number(v))}
          options={KEEP.map((v) => ({ value: v, label: `${v}개` }))}
        />
      </div>
      {data?.last_error && (
        <p className="m-0 text-[12px] text-danger">
          마지막 자동 백업 실패: {data.last_error}
        </p>
      )}
      {backups.length === 0 ? (
        <Empty>아직 백업이 없어요.</Empty>
      ) : (
        <ul className="m-0 flex list-none flex-col p-0">
          {backups.map((b) => (
            <li
              key={b.name}
              className="flex items-center gap-3 border-b border-line-soft py-2 text-[13.5px] last:border-b-0"
            >
              <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-text-2">
                {b.name}
              </span>
              <span className="text-meta">{formatTime(b.created_at)}</span>
              <span className="w-16 text-right text-meta">{size(b.size)}</span>
            </li>
          ))}
        </ul>
      )}
      <ErrorText error={now.error ?? keep.error} />
    </section>
  );
}
