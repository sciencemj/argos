import { t } from "./i18n";
import type { Option } from "./ui";

export const FULL_AUTO_SETTING = "/settings?tab=automation";

/** A menu of permission modes with 전부 자동 behind a padlock until it is allowed in the
 * settings, where picking it leads. */
export function lockFullAuto<T extends string>(
  options: Option<T>[],
  allowed: boolean | undefined,
  unlock: () => void,
): Option<T>[] {
  if (allowed) return options;
  return options.map((option) =>
    option.value === "full_auto"
      ? {
          ...option,
          hint: t(
            "지우는 일까지 묻지 않고 해요. 지금은 잠겨 있어서, 누르면 허용하는 설정으로 가요",
            "Never asks, even before deleting. It's locked now: choose it to open the setting that allows it",
          ),
          locked: unlock,
        }
      : option,
  );
}
