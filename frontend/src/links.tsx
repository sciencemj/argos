import { inDesktopApp, openExternal } from "./desktop";
import { showToast } from "./toast";

const OPENS = new Set(["http:", "https:", "mailto:"]);

/** A link that may be opened outside: absolute http(s) with a host, or mailto. */
export function openable(href: string): URL | null {
  try {
    const url = new URL(href);
    if (!OPENS.has(url.protocol)) return null;
    return url.protocol === "mailto:" || url.hostname ? url : null;
  } catch {
    return null; // relative paths and the like
  }
}

function copy(text: string) {
  void navigator.clipboard?.writeText(text).then(
    () => showToast({ text: "주소를 복사했어요." }),
    () => showToast({ text: "주소를 복사하지 못했어요." }),
  );
}

/** Links come from model output and web pages: a click shows where it goes and lets the
 * user copy it or open it in a new window (the default browser in the desktop app). */
export function confirmLink(href: string) {
  const url = openable(href);
  const where = url && (url.protocol === "mailto:" ? url.pathname : url.host);
  showToast({
    text: url
      ? "바깥 링크예요. 열기 전에 주소를 확인해 주세요."
      : "열 수 없는 주소예요. 복사만 할 수 있어요.",
    detail: (
      <>
        {where && <strong className="block font-sans">{where}</strong>}
        {url?.href ?? href}
      </>
    ),
    actions: [
      { label: "주소 복사", run: () => copy(url?.href ?? href) },
      ...(url
        ? [
            {
              label: "새 창에서 열기",
              run: () => {
                if (inDesktopApp()) void openExternal(url.href);
                else window.open(url.href, "_blank", "noopener,noreferrer");
              },
            },
          ]
        : []),
    ],
  });
}
