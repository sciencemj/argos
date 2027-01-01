import { type FormEvent, useState } from "react";
import { useNavigate } from "react-router";
import {
  type Bot,
  type PermissionMode,
  useCreateBot,
  useDeleteBot,
  useFullAuto,
  useProviders,
  useUpdateBot,
} from "./api";
import { FULL_AUTO_SETTING, lockFullAuto } from "./fullAuto";
import { t } from "./i18n";
import { ProviderModelField } from "./modelPicker";
import {
  btn,
  ConfirmDialog,
  Dialog,
  ErrorText,
  field,
  label,
  SelectMenu,
} from "./ui";

const INHERIT = "inherit";
const AUTO = "auto";
const MODES = [
  { value: INHERIT, label: t("스페이스 설정 따르기", "Same as the space") },
  { value: "ask", label: t("매번 묻기", "Ask every time") },
  {
    value: "auto_edit",
    label: t("자동 편집", "Auto edit"),
    hint: t("지우기 전에는 물어요", "Still asks before deleting"),
  },
  {
    value: "full_auto",
    label: t("전부 자동", "Full auto"),
    hint: t(
      "지우는 일까지 묻지 않아요. 스페이스도 ‘전부 자동’일 때만 그래요",
      "Never asks, even before deleting. Only when the space is set to “Full auto” too",
    ),
  },
];

/** Creates a bot, or edits / deletes `bot`. */
export function BotDialog({
  open,
  bot,
  onClose,
}: {
  open: boolean;
  bot?: Bot;
  onClose: () => void;
}) {
  // Remounted per bot (key), so the form starts from that bot's values.
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={bot ? t("봇 고치기", "Edit bot") : t("봇 추가", "Add bot")}
    >
      {open && <BotForm key={bot?.id ?? "new"} bot={bot} onClose={onClose} />}
    </Dialog>
  );
}

function BotForm({ bot, onClose }: { bot?: Bot; onClose: () => void }) {
  const { data: providers = [] } = useProviders();
  const create = useCreateBot();
  const update = useUpdateBot();
  const remove = useDeleteBot();
  const [confirming, setConfirming] = useState(false);
  const [displayName, setDisplayName] = useState(bot?.display_name ?? "");
  const [name, setName] = useState(bot?.name ?? "");
  const [prompt, setPrompt] = useState(bot?.system_prompt ?? "");
  const [providerId, setProviderId] = useState(bot?.provider_id ?? AUTO);
  const [model, setModel] = useState(bot?.model ?? "");
  const [mode, setMode] = useState<string>(bot?.permission_mode ?? INHERIT);
  const { data: fullAuto } = useFullAuto();
  const navigate = useNavigate();
  const [leaving, setLeaving] = useState(false);
  const write = bot ? update : create;
  const changed =
    displayName !== (bot?.display_name ?? "") ||
    name !== (bot?.name ?? "") ||
    prompt !== (bot?.system_prompt ?? "") ||
    providerId !== (bot?.provider_id ?? AUTO) ||
    model !== (bot?.model ?? "") ||
    mode !== (bot?.permission_mode ?? INHERIT);
  const unlock = () => {
    onClose();
    navigate(FULL_AUTO_SETTING);
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const body = {
      name: name.trim(),
      display_name: displayName.trim(),
      system_prompt: prompt,
      provider_id: providerId === AUTO ? null : providerId,
      model: providerId === AUTO || !model.trim() ? null : model.trim(),
      permission_mode: mode === INHERIT ? null : (mode as PermissionMode),
    };
    if (bot) update.mutate({ id: bot.id, ...body }, { onSuccess: onClose });
    else create.mutate(body, { onSuccess: onClose });
  };

  return (
    <form className="flex flex-col gap-5" onSubmit={submit}>
      <label className="flex flex-col gap-1">
        <span className={label}>{t("이름", "Name")}</span>
        <input
          className={field}
          value={displayName}
          onChange={(e) => {
            setDisplayName(e.target.value);
            // Suggest an id from an English name while the id is untouched.
            if (!bot && (name === "" || name === slug(displayName)))
              setName(slug(e.target.value));
          }}
          placeholder={t("예: 논문 도우미", "e.g. Paper helper")}
          required
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className={label}>
          {t(
            "아이디 (영문 소문자, 숫자, - _)",
            "ID (lowercase letters, numbers, - _)",
          )}
        </span>
        <input
          className={`${field} font-mono`}
          value={name}
          onChange={(e) => setName(e.target.value.toLowerCase())}
          pattern="[a-z0-9_-]{1,40}"
          placeholder="paper-helper"
          required
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className={label}>
          {t("지침 (시스템 프롬프트)", "Instructions (system prompt)")}
        </span>
        <textarea
          className="min-h-[96px] w-full resize-y rounded-xl border border-line bg-transparent p-2.5 text-[13.5px] text-text outline-none focus:border-ink"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder={t(
            "비우면 Argos 기본 지침을 써요",
            "Leave empty to use the default Argos instructions",
          )}
        />
      </label>
      <div className="flex flex-col gap-1">
        <span className={label}>{t("모델 연결", "Model connection")}</span>
        <SelectMenu
          label={t("모델 연결", "Model connection")}
          value={providerId}
          onChange={(id) => {
            setProviderId(id);
            setModel(""); // another connection has other models
          }}
          options={[
            {
              value: AUTO,
              label: t("자동 (라우터가 고름)", "Auto (the router chooses)"),
            },
            ...providers.map((p) => ({
              value: p.id,
              label: p.name,
              hint: p.model_id,
            })),
          ]}
        />
      </div>
      {providerId !== AUTO && (
        <div className="flex flex-col gap-1">
          <span className={label}>{t("모델", "Model")}</span>
          <ProviderModelField
            label={t("모델", "Model")}
            providerId={providerId}
            value={model}
            onChange={setModel}
            top={t("연결의 기본 모델", "Connection's default")}
          />
        </div>
      )}
      <div className="flex flex-col gap-1">
        <span className={label}>{t("권한", "Permissions")}</span>
        <SelectMenu
          label={t("권한", "Permissions")}
          up
          value={mode}
          onChange={setMode}
          options={lockFullAuto(MODES, fullAuto?.allowed, () =>
            changed ? setLeaving(true) : unlock(),
          )}
        />
      </div>
      <ErrorText error={write.error ?? remove.error} />
      <div className="flex items-center justify-end gap-2">
        {bot && (
          <button
            type="button"
            className={`${btn.ghost} mr-auto text-danger`}
            onClick={() => setConfirming(true)}
          >
            {t("지우기", "Delete")}
          </button>
        )}
        <button type="button" className={btn.ghost} onClick={onClose}>
          {t("취소", "Cancel")}
        </button>
        <button
          type="submit"
          className={btn.cta}
          disabled={!displayName.trim() || !name.trim() || write.isPending}
        >
          {bot ? t("저장", "Save") : t("추가하기", "Add")}
        </button>
      </div>
      <ConfirmDialog
        open={leaving}
        title={t("설정으로 갈까요?", "Go to Settings?")}
        message={t(
          "여기에 쓴 내용은 저장되지 않아요.",
          "What you entered here won't be saved.",
        )}
        confirm={t("설정으로 가기", "Go to Settings")}
        onClose={() => setLeaving(false)}
        onConfirm={unlock}
      />
      {bot && (
        <ConfirmDialog
          open={confirming}
          title={t("봇을 지울까요?", "Delete this bot?")}
          message={t(
            `‘${bot.display_name}’ 봇과 그 설정을 지워요. 활동에서 되돌릴 수 있어요.`,
            `This deletes “${bot.display_name}” and its settings. You can undo this in Activity.`,
          )}
          confirm={t("지우기", "Delete")}
          danger
          onClose={() => setConfirming(false)}
          onConfirm={() => remove.mutate(bot.id, { onSuccess: onClose })}
        />
      )}
    </form>
  );
}

function slug(value: string): string {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
}
