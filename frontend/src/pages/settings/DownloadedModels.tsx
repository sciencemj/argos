import { useState } from "react";
import {
  type DownloadedModel,
  useDeleteModels,
  useDownloadedModels,
} from "../../api";
import { btn, ConfirmDialog, Dialog, ErrorText } from "../../ui";
import { bytes as size } from "./JobProgress";

const KIND: Record<DownloadedModel["kind"], string> = {
  chat: "대화",
  router: "라우터",
  embeddings: "자료 검색",
  voice: "음성 인식",
};

const USED_BY: Record<NonNullable<DownloadedModel["used_by"]>, string> = {
  connection: "켜진 연결의 기본 모델",
  router: "라우터가 쓰는 중",
  bot: "봇이 쓰는 중",
  embeddings: "자료 검색 모델로 고름",
  voice: "음성 인식 모델로 고름",
};

const id = (m: DownloadedModel) => `${m.store}/${m.key}`;

/** Picks several downloaded models (any catalog) and deletes them in one go. Models in
 * use say why and cannot be picked. */
export function DownloadedModels({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { data: models = [] } = useDownloadedModels(open);
  const remove = useDeleteModels();
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [confirm, setConfirm] = useState(false);
  const chosen = models.filter((m) => picked.has(id(m)) && !m.used_by);
  const freed = chosen.reduce((sum, m) => sum + m.size, 0);
  const toggle = (m: DownloadedModel) =>
    setPicked((now) => {
      const next = new Set(now);
      if (!next.delete(id(m))) next.add(id(m));
      return next;
    });
  const close = () => {
    setPicked(new Set());
    remove.reset();
    onClose();
  };
  return (
    <>
      <Dialog open={open} onClose={close} title="받은 모델 정리">
        <p className="m-0 text-[13px] text-text-2">
          지울 모델을 고르세요. 쓰는 중인 모델은 다른 모델로 바꾼 뒤 지울 수
          있어요.
        </p>
        <ul className="m-0 mt-3 flex max-h-[50vh] list-none flex-col overflow-y-auto p-0">
          {models.map((m) => (
            <li
              key={id(m)}
              className="border-b border-line-soft py-2 last:border-b-0"
            >
              <label className="flex items-center gap-2.5 text-[13.5px]">
                <input
                  type="checkbox"
                  className="size-4 accent-[var(--cta)]"
                  checked={picked.has(id(m)) && !m.used_by}
                  disabled={m.used_by != null}
                  onChange={() => toggle(m)}
                />
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="text-ink">{m.label}</span>
                  <span className="text-[12px] text-meta">
                    {KIND[m.kind]}
                    {m.used_by && ` · ${USED_BY[m.used_by]}`}
                  </span>
                </span>
                <span className="text-[12px] text-text-2 tabular-nums">
                  {size(m.size)}
                </span>
              </label>
            </li>
          ))}
          {models.length === 0 && (
            <li className="py-2 text-[13px] text-meta">받은 모델이 없어요.</li>
          )}
        </ul>
        <ErrorText error={remove.error} />
        <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
          {chosen.length > 0 && (
            <span className="mr-auto text-[12px] text-text-2">
              {chosen.length}개 · {size(freed)}
            </span>
          )}
          <button type="button" className={btn.ghost} onClick={close}>
            닫기
          </button>
          <button
            type="button"
            className={btn.danger}
            disabled={chosen.length === 0 || remove.isPending}
            onClick={() => setConfirm(true)}
          >
            지우기
          </button>
        </div>
      </Dialog>
      <ConfirmDialog
        open={open && confirm}
        title={`모델 ${chosen.length}개를 지울까요?`}
        message={`${chosen
          .map((m) => `· ${m.label} (${size(m.size)})`)
          .join(
            "\n",
          )}\n\n${size(freed)}를 비워요. 다시 쓰려면 다시 받아야 해요.`}
        confirm="지우기"
        danger
        onConfirm={() => {
          setConfirm(false);
          remove.mutate(
            chosen.map(({ store, key }) => ({ store, key })),
            { onSuccess: () => setPicked(new Set()) },
          );
        }}
        onClose={() => setConfirm(false)}
      />
    </>
  );
}
