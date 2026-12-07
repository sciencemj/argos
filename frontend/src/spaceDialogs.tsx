import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import {
  type Space,
  useCreateSpace,
  useDeleteSpace,
  useUpdateSpace,
} from "./api";
import { btn, ConfirmDialog, Dialog, ErrorText, field, label } from "./ui";

/** "비공개 · 클라우드 안 씀": the space's turns stay on this Mac or my network. */
function PrivateToggle({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="flex cursor-pointer items-start gap-2.5">
      <input
        type="checkbox"
        className="mt-0.5 size-4 shrink-0 accent-[var(--cta)]"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span className="flex flex-col gap-0.5">
        <span className="text-[13.5px] text-text">비공개 · 클라우드 안 씀</span>
        <span className="text-[12px] text-meta">
          이 스페이스의 대화는 이 Mac이나 내 네트워크의 모델만 써요.
        </span>
      </span>
    </label>
  );
}

export function AddSpaceDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const [name, setName] = useState("");
  const [hidden, setHidden] = useState(false);
  const create = useCreateSpace();
  const navigate = useNavigate();
  const close = () => {
    setName("");
    setHidden(false);
    create.reset();
    onClose();
  };
  return (
    <Dialog open={open} onClose={close} title="스페이스 추가">
      <form
        className="flex flex-col gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate(
            { name: name.trim(), private: hidden },
            {
              onSuccess: (space) => {
                close();
                navigate(`/s/${space.id}`);
              },
            },
          );
        }}
      >
        <label className="flex flex-col gap-1">
          <span className={label}>이름</span>
          <input
            className={field}
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="예: 알고리즘, 졸업 프로젝트"
            required
          />
        </label>
        <PrivateToggle checked={hidden} onChange={setHidden} />
        <ErrorText error={create.error} />
        <div className="flex justify-end gap-2">
          <button type="button" className={btn.ghost} onClick={close}>
            취소
          </button>
          <button
            type="submit"
            className={btn.cta}
            disabled={!name.trim() || create.isPending}
          >
            추가하기
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** Rename, make private, or delete a space. Built-in (system) spaces only rename. */
export function SpaceSettingsDialog({
  space,
  open,
  onClose,
}: {
  space: Space;
  open: boolean;
  onClose: () => void;
}) {
  const [name, setName] = useState(space.name);
  const [hidden, setHidden] = useState(space.private);
  const [confirming, setConfirming] = useState(false);
  const update = useUpdateSpace();
  const remove = useDeleteSpace();
  const navigate = useNavigate();
  // Start from the space as it is now each time the dialog opens.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset on open only
  useEffect(() => {
    if (!open) return;
    setName(space.name);
    setHidden(space.private);
  }, [open]);
  const close = () => {
    update.reset();
    remove.reset();
    onClose();
  };
  const changed = name.trim() !== space.name || hidden !== space.private;
  return (
    <Dialog open={open} onClose={close} title="스페이스 설정">
      <form
        className="flex flex-col gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          update.mutate(
            {
              spaceId: space.id,
              body: { name: name.trim(), private: hidden },
            },
            { onSuccess: onClose },
          );
        }}
      >
        <label className="flex flex-col gap-1">
          <span className={label}>이름</span>
          <input
            className={field}
            value={name}
            onChange={(event) => setName(event.target.value)}
            required
          />
        </label>
        <PrivateToggle checked={hidden} onChange={setHidden} />
        <ErrorText error={update.error ?? remove.error} />
        <div className="flex items-center gap-2">
          {space.kind !== "system" && (
            <button
              type="button"
              className={btn.danger}
              disabled={remove.isPending}
              onClick={() => setConfirming(true)}
            >
              스페이스 삭제
            </button>
          )}
          <button
            type="button"
            className={`${btn.ghost} ml-auto`}
            onClick={close}
          >
            취소
          </button>
          <button
            type="submit"
            className={btn.cta}
            disabled={!name.trim() || !changed || update.isPending}
          >
            저장
          </button>
        </div>
      </form>
      <ConfirmDialog
        open={confirming}
        title="스페이스를 지울까요?"
        message={`#${space.name}을(를) 지우면 되돌릴 수 없어요. 대화나 할 일, 일정이 남아 있으면 먼저 지워야 해요.`}
        confirm="지우기"
        danger
        // mutateAsync: the page under this dialog may unmount once the space is gone.
        onConfirm={
          () =>
            remove
              .mutateAsync(space.id)
              .then(() => {
                onClose();
                navigate("/today");
              })
              .catch(() => {}) // shown by remove.error
        }
        onClose={() => setConfirming(false)}
      />
    </Dialog>
  );
}
