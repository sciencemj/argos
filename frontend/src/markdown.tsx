import { memo, type ReactNode, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { t } from "./i18n";
import { CheckIcon, CopyIcon } from "./icons";
import { confirmLink } from "./links";

/** Plain text of a rendered node tree (the code block's copy source). */
function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (node && typeof node === "object" && "props" in node)
    return textOf((node.props as { children?: ReactNode }).children);
  return "";
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard
      ?.writeText(textOf(children).replace(/\n$/, ""))
      .then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      });
  };
  return (
    <div className="group relative">
      <pre className="m-0 overflow-x-auto rounded-xl border border-line-soft bg-inset px-3.5 py-3 font-mono text-[12px] leading-[1.6] text-text">
        {children}
      </pre>
      <button
        type="button"
        aria-label={
          copied ? t("복사했어요", "Copied") : t("코드 복사", "Copy code")
        }
        title={t("코드 복사", "Copy code")}
        onClick={copy}
        className="absolute top-1.5 right-1.5 inline-flex size-7 cursor-pointer items-center justify-center rounded-lg border border-line-soft bg-card text-text-3 opacity-0 transition-opacity group-hover:opacity-100 hover:text-ink focus-visible:opacity-100 max-md:opacity-100"
      >
        <span
          key={String(copied)}
          className={copied ? "success-check text-ink" : "icon-in"}
        >
          {copied ? <CheckIcon size={13} /> : <CopyIcon size={13} />}
        </span>
      </button>
    </div>
  );
}

const components: Components = {
  h1: ({ children }) => (
    <h3 className="m-0 text-[20px] font-medium text-ink">{children}</h3>
  ),
  h2: ({ children }) => (
    <h3 className="m-0 text-[15px] font-medium text-ink">{children}</h3>
  ),
  h3: ({ children }) => (
    <h4 className="m-0 text-[15px] font-medium text-ink">{children}</h4>
  ),
  h4: ({ children }) => (
    <h5 className="m-0 text-[15px] font-medium text-ink">{children}</h5>
  ),
  p: ({ children }) => <p className="m-0">{children}</p>,
  ul: ({ children }) => (
    <ul className="m-0 flex list-disc flex-col gap-1 pl-5">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="m-0 flex list-decimal flex-col gap-1 pl-5">{children}</ol>
  ),
  // react-markdown empties unsafe URLs (javascript: and the like): plain text then.
  // Never a real href: no click, middle click or context menu can open it or move the
  // app window. The toast shows the address first and opens it from there.
  a: ({ href, children }) =>
    href ? (
      // biome-ignore lint/a11y/useSemanticElements: an <a> would need the real href
      <span
        role="link"
        tabIndex={0}
        title={href}
        className="cursor-pointer underline decoration-line underline-offset-[3px] hover:decoration-text-3"
        onClick={() => confirmLink(href)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            confirmLink(href);
          }
        }}
      >
        {children}
      </span>
    ) : (
      <span>{children}</span>
    ),
  blockquote: ({ children }) => (
    <blockquote className="m-0 flex flex-col gap-2 border-l-2 border-line pl-3 text-text-2">
      {children}
    </blockquote>
  ),
  hr: () => <hr className="my-1 w-full border-0 border-t border-line-soft" />,
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  // Inline code; inside <pre> the block styles win.
  code: ({ children, className }) => (
    <code
      className={`${className ?? ""} rounded-md bg-inset px-1 py-px font-mono text-[0.88em] [pre_&]:bg-transparent [pre_&]:p-0 [pre_&]:text-[1em]`}
    >
      {children}
    </code>
  ),
  table: ({ children }) => (
    <div className="overflow-x-auto">
      <table className="border-collapse text-[13.5px]">{children}</table>
    </div>
  ),
  th: ({ children }) => (
    <th className="border border-line-soft bg-inset px-2.5 py-1.5 text-left font-medium">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="border border-line-soft px-2.5 py-1.5 align-top">
      {children}
    </td>
  ),
  img: ({ alt }) => (
    <span className="text-meta">
      [{t("이미지", "Image")}: {alt}]
    </span>
  ),
};

/** An assistant reply as Markdown (GFM: tables, lists, fenced code). Raw HTML in the
 * text is dropped, links open outside, images stay text (no remote loads). */
export const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <div className="flex flex-col gap-2.5 text-[15px] leading-[1.65] text-text select-text">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        components={components}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
});
