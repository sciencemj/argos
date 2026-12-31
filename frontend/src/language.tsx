import { useMutation } from "@tanstack/react-query";
import { type Language, language, setLanguage } from "./i18n";
import { ErrorText, segment } from "./ui";

// The same in both languages: whoever cannot read this one still finds the other.
export const LANGUAGE_TITLE = "언어 · Language";
const LANGUAGES: [Language, string][] = [
  ["ko", "한국어"],
  ["en", "English"],
];

/** The interface's language; another one opens the page again. */
export function LanguageChoice() {
  const change = useMutation({ mutationFn: setLanguage });
  return (
    <>
      <fieldset
        aria-label={LANGUAGE_TITLE}
        className="m-0 flex flex-wrap gap-2 border-0 p-0"
      >
        {LANGUAGES.map(([value, name]) => (
          <button
            key={value}
            type="button"
            lang={value}
            aria-pressed={language() === value}
            disabled={change.isPending}
            className={segment(language() === value)}
            onClick={() => value !== language() && change.mutate(value)}
          >
            {name}
          </button>
        ))}
      </fieldset>
      <ErrorText error={change.error} />
    </>
  );
}
