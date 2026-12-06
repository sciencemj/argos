import { useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router";
import { useCreateSpace, useSpaces } from "../api";
import { DogIcon, PlusIcon, SettingsIcon } from "../icons";
import { btn, Dialog, ErrorText, field, label } from "../ui";

const BUTTON = 42;
const GAP = 10;
const TOP = 14;

const railButton =
  "relative z-10 flex size-[42px] shrink-0 items-center justify-center rounded-xl text-text-3 transition-transform hover:text-ink active:scale-90";

/** 68px rail: home (오늘), spaces, add space, settings. */
export function Rail() {
  const { data: spaces = [] } = useSpaces();
  const { pathname } = useLocation();
  const [adding, setAdding] = useState(false);
  const workspaces = spaces.filter((s) => s.kind !== "system");
  // Index of the selected rail button (0 = home), -1 when none is (settings, activity).
  const active = pathname.startsWith("/today")
    ? 0
    : workspaces.findIndex((s) => pathname.startsWith(`/s/${s.id}`)) + 1 || -1;

  return (
    <nav
      aria-label="영역"
      className="relative flex min-h-0 flex-col items-center gap-2.5 overflow-y-auto border-r border-line-soft bg-rail py-3.5"
    >
      {active >= 0 && (
        <span
          aria-hidden="true"
          className="rail-pill absolute left-[12px] size-[42px] rounded-xl border border-line bg-card shadow-raised"
          style={{ top: TOP + active * (BUTTON + GAP) }}
        />
      )}
      <NavLink
        to="/today"
        aria-label="오늘"
        className={`${railButton} ${active === 0 ? "text-ink" : ""}`}
      >
        <DogIcon size={28} />
      </NavLink>
      {workspaces.map((space, index) => (
        <NavLink
          key={space.id}
          to={`/s/${space.id}`}
          aria-label={space.name}
          title={space.name}
          className={`${railButton} text-[15px] font-medium ${active === index + 1 ? "text-ink" : ""}`}
        >
          {space.icon ?? space.name.slice(0, 1).toUpperCase()}
        </NavLink>
      ))}
      <button
        type="button"
        aria-label="영역 추가"
        className={railButton}
        onClick={() => setAdding(true)}
      >
        <PlusIcon size={18} />
      </button>
      <NavLink
        to="/settings"
        aria-label="설정"
        className={({ isActive }) =>
          `${railButton} mt-auto ${isActive ? "bg-inset text-ink" : ""}`
        }
      >
        <SettingsIcon size={18} />
      </NavLink>
      <AddSpaceDialog open={adding} onClose={() => setAdding(false)} />
    </nav>
  );
}

function AddSpaceDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const [name, setName] = useState("");
  const create = useCreateSpace();
  const navigate = useNavigate();
  const close = () => {
    setName("");
    create.reset();
    onClose();
  };
  return (
    <Dialog open={open} onClose={close} title="영역 추가">
      <form
        className="flex flex-col gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate(name, {
            onSuccess: (space) => {
              close();
              navigate(`/s/${space.id}`);
            },
          });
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
