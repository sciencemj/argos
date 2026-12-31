import ts from "typescript";
import { expect, test } from "vitest";

// Every wording is in both languages: Hangul only stands in the Korean half of a t().
// The findings of a few files: `bunx vitest run src/i18n.guard.test.ts | grep src/chat.tsx`

// Formats take their language from locale(), not from "ko-KR".
const KOREAN = /[\u3131-\u318e\uac00-\ud7a3]|^ko-KR$/;

// Hangul that is no wording of the interface: file -> [the whole string, why it stays].
const ALLOWED: Record<string, [RegExp, string][]> = {
  "src/language.tsx": [
    [/^(언어 · Language|한국어)$/, "languages in their own names"],
  ],
};

const isText = (node: ts.Node): node is ts.LiteralLikeNode =>
  ts.isStringLiteral(node) ||
  ts.isJsxText(node) ||
  ts.isNoSubstitutionTemplateLiteral(node) ||
  ts.isTemplateHead(node) ||
  ts.isTemplateMiddleOrTemplateTail(node);

/** Which argument of the closest t() around it the node is in; -1: in none. */
function argument(node: ts.Node): number {
  for (let at = node; at.parent; at = at.parent) {
    const call = at.parent;
    if (
      ts.isCallExpression(call) &&
      ts.isIdentifier(call.expression) &&
      call.expression.text === "t"
    )
      return call.arguments.indexOf(at as ts.Expression);
  }
  return -1;
}

/** `file:line: why: text` for each Hangul string, template or JSX text that is not in
 * the first argument of a t(). */
function findings(file: string, source: string): string[] {
  const tree = ts.createSourceFile(
    file,
    source,
    ts.ScriptTarget.Latest,
    true,
    file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  const found: string[] = [];
  const visit = (node: ts.Node) => {
    if (isText(node) && KOREAN.test(node.text)) {
      const at = argument(node);
      const allowed = ALLOWED[file]?.some(([text]) => text.test(node.text));
      if (at !== 0 && !allowed) {
        // JSX text starts at the line break before its words.
        const start = node.getStart(tree) + node.getText(tree).search(/\S/);
        const line = tree.getLineAndCharacterOfPosition(start).line + 1;
        const why = at === 1 ? "Hangul in the English" : "not in t()";
        const text = node.text.trim().replace(/\s+/g, " ").slice(0, 80);
        found.push(`${file}:${line}: ${why}: ${text}`);
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return found;
}

test("the guard sees what it should", () => {
  const source = `// 주석
const A = "가";
const B = t("나", "b");
const C = t(\`\${n}개\`, \`\${n} 개\`);
const D = /오늘|내일/;
const E = (
  <p title={t("다", "c")} aria-label="라">
    마
    {t(<b>바</b>, <b>d</b>)}
    {\`\${n}사\`}
  </p>
);
const F = t("아", list.map((x) => t("자", "e")));
const G = n.toLocaleString("ko-KR");`;
  expect(findings("src/x.tsx", source)).toEqual([
    "src/x.tsx:2: not in t(): 가",
    "src/x.tsx:4: Hangul in the English: 개",
    "src/x.tsx:7: not in t(): 라",
    "src/x.tsx:8: not in t(): 마",
    "src/x.tsx:10: not in t(): 사",
    "src/x.tsx:14: not in t(): ko-KR",
  ]);
});

test("every wording is in both languages", () => {
  const files = import.meta.glob<string>(
    [
      "./**/*.{ts,tsx}",
      "!./**/*.test.{ts,tsx}",
      "!./test-*.{ts,tsx}",
      "!./fixtures.ts",
    ],
    { query: "?raw", import: "default", eager: true },
  );
  const found = Object.entries(files).flatMap(([path, source]) =>
    findings(path.replace("./", "src/"), source),
  );
  if (found.length) expect.fail(`\n${found.join("\n")}`);
});
