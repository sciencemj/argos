import { type FormEvent, useRef, useState } from "react";
import {
  type Citation,
  type KnowledgeDoc,
  type Space,
  useDeleteDoc,
  useIndexNow,
  useKnowledgeSearch,
  useLinkFolder,
  useSpaceKnowledge,
  useUnlinkSource,
  useUploadFiles,
} from "../api";
import { t } from "../i18n";
import { CloseIcon, PlusIcon } from "../icons";
import { showToast } from "../toast";
import { btn, Chip, Empty, ErrorText, field } from "../ui";

const panel = "flex flex-col gap-3";
const inline = field.replace("w-full ", "");
const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.md,.markdown,.txt";

const SOURCE: Record<KnowledgeDoc["source_type"], string> = {
  upload: t("업로드", "Uploaded"),
  linked_folder: t("연결 폴더", "Connected folder"),
  obsidian: t("옵시디언", "Obsidian"),
};

const STATUS: Record<KnowledgeDoc["status"], string> = {
  pending: t("대기", "Waiting"),
  indexing: t("색인 중", "Indexing"),
  ready: t("완료", "Ready"),
  error: t("오류", "Error"),
};

function Status({ doc }: { doc: KnowledgeDoc }) {
  if (doc.status === "error")
    return (
      <span className="shrink-0 rounded-full bg-danger-bg px-[9px] py-0.5 text-[12px] font-medium text-danger">
        {STATUS.error}
      </span>
    );
  return <Chip>{STATUS[doc.status]}</Chip>;
}

function details(doc: KnowledgeDoc): string {
  const parts = [
    t(
      `조각 ${doc.chunk_count}개`,
      `${doc.chunk_count} ${doc.chunk_count === 1 ? "passage" : "passages"}`,
    ),
  ];
  if (doc.page_count)
    parts.push(
      t(
        `${doc.page_count}쪽`,
        `${doc.page_count} ${doc.page_count === 1 ? "page" : "pages"}`,
      ),
    );
  if (doc.parser) parts.push(doc.parser);
  if (doc.status === "ready" && !doc.embed_model)
    parts.push(t("글자 검색만", "Text search only"));
  return parts.join(" · ");
}

function DocRow({ doc }: { doc: KnowledgeDoc }) {
  const remove = useDeleteDoc();
  // The file itself goes, so it waits for the toast: 되돌리기 only cancels.
  const [gone, setGone] = useState(false);
  if (gone && !remove.error) return null;
  return (
    <li className="flex flex-col gap-1 border-b border-line-soft py-2 text-[13.5px] last:border-b-0">
      <div className="flex min-h-9 flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-ink" title={doc.rel_path}>
          {doc.rel_path}
        </span>
        <Chip>{SOURCE[doc.source_type]}</Chip>
        <Status doc={doc} />
        {doc.source_type === "upload" && (
          <button
            type="button"
            aria-label={t(`${doc.title} 지우기`, `Delete ${doc.title}`)}
            className={`${btn.icon} row-tools`}
            disabled={remove.isPending}
            onClick={() => {
              setGone(true);
              showToast({
                text: t("자료를 지웠어요", "File deleted"),
                undo: () => setGone(false),
                commit: () => remove.mutate(doc.id),
              });
            }}
          >
            <CloseIcon size={14} />
          </button>
        )}
      </div>
      <span className="text-[12px] text-meta">{details(doc)}</span>
      {doc.error && (
        <span className="text-[12px] break-all text-danger">{doc.error}</span>
      )}
      <ErrorText error={remove.error} />
    </li>
  );
}

function CitationCard({ hit }: { hit: Citation }) {
  const where = [
    hit.page ? t(`${hit.page}쪽`, `p. ${hit.page}`) : null,
    hit.section ? hit.section : null,
  ].filter(Boolean);
  return (
    <li className="flex flex-col gap-1.5 rounded-2xl bg-inset p-3">
      <div className="flex flex-wrap items-center gap-2 text-[13.5px]">
        <span className="font-medium text-ink">{hit.rel_path}</span>
        {where.length > 0 && (
          <span className="text-meta">· {where.join(" · ")}</span>
        )}
        <span className="ml-auto flex gap-1">
          {hit.matched.map((m) => (
            <Chip key={m}>
              {m === "lexical" ? t("글자", "Text") : t("의미", "Semantic")}
            </Chip>
          ))}
        </span>
      </div>
      <p className="m-0 text-[12px] whitespace-pre-line text-text-2">
        {hit.snippet}
      </p>
    </li>
  );
}

function Search({ space }: { space: Space }) {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [here, setHere] = useState(true);
  const search = useKnowledgeSearch(query, here ? space.id : undefined);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setQuery(text.trim());
  };
  return (
    <section className={panel} aria-label={t("자료 검색", "Search files")}>
      <h2 className="m-0 text-[15px] font-medium text-ink">
        {t("자료 검색", "Search files")}
      </h2>
      <form className="flex flex-wrap items-center gap-3" onSubmit={submit}>
        <input
          aria-label={t("자료에서 찾을 내용", "What to find in your files")}
          className={`${inline} min-w-0 flex-1`}
          placeholder={t(
            "예: 라운드 로빈 스케줄링",
            "e.g. round-robin scheduling",
          )}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <label className="flex items-center gap-1.5 text-[12px] text-text-2">
          <input
            type="checkbox"
            className="size-4 accent-[var(--cta)]"
            checked={here}
            onChange={(e) => setHere(e.target.checked)}
          />
          {t("이 스페이스만", "This space only")}
        </label>
        <button type="submit" className={btn.outline} disabled={!text.trim()}>
          {t("찾기", "Search")}
        </button>
      </form>
      <ErrorText error={search.error} />
      {query &&
        search.isSuccess &&
        (search.data.length === 0 ? (
          <Empty>{t("찾은 내용이 없어요.", "No matches.")}</Empty>
        ) : (
          <ol className="m-0 flex list-none flex-col gap-2 p-0">
            {search.data.map((hit) => (
              <CitationCard key={hit.chunk_id} hit={hit} />
            ))}
          </ol>
        ))}
    </section>
  );
}

function Folders({ space }: { space: Space }) {
  const { data } = useSpaceKnowledge(space.id);
  const link = useLinkFolder(space.id);
  const unlink = useUnlinkSource();
  const [path, setPath] = useState("");
  const folders = (data?.sources ?? []).filter((s) => s.kind === "folder");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (path.trim()) link.mutate(path.trim(), { onSuccess: () => setPath("") });
  };
  return (
    <section
      className={panel}
      aria-label={t("연결한 폴더", "Connected folders")}
    >
      <h2 className="m-0 text-[15px] font-medium text-ink">
        {t("연결한 폴더", "Connected folders")}
      </h2>
      <p className="m-0 text-[12px] text-meta">
        {t(
          "이 Mac의 폴더를 읽기 전용으로 색인해요. 파일이 바뀌면 다시 색인해요.",
          "Index a folder on this Mac, read-only. Changed files are indexed again.",
        )}
      </p>
      <form className="flex flex-wrap items-center gap-3" onSubmit={submit}>
        <input
          aria-label={t("연결할 폴더 경로", "Path of the folder to connect")}
          className={`${inline} min-w-0 flex-1 font-mono text-[13.5px]`}
          placeholder={t(
            "/Users/나/Documents/강의자료",
            "/Users/me/Documents/Lectures",
          )}
          value={path}
          onChange={(e) => setPath(e.target.value)}
        />
        <button
          type="submit"
          className={btn.outline}
          disabled={!path.trim() || link.isPending}
        >
          {t("연결", "Connect")}
        </button>
      </form>
      <ErrorText error={link.error ?? unlink.error} />
      {folders.length > 0 && (
        <ul className="m-0 flex list-none flex-col p-0">
          {folders.map((f) => (
            <li
              key={f.id}
              className="flex min-h-10 items-center gap-2 border-b border-line-soft text-[13.5px] last:border-b-0"
            >
              <span className="min-w-0 flex-1 truncate font-mono text-text-2">
                {f.path}
              </span>
              <button
                type="button"
                className={btn.ghost}
                disabled={unlink.isPending}
                onClick={() => unlink.mutate(f.id)}
              >
                {t("연결 해제", "Disconnect")}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** A space's documents: uploads, linked folders (and the vault), their indexing state,
 * and hybrid search with citations. */
export function KnowledgeTab({ space }: { space: Space }) {
  const { data, isPending, error } = useSpaceKnowledge(space.id);
  const upload = useUploadFiles(space.id);
  const index = useIndexNow();
  const picker = useRef<HTMLInputElement>(null);
  const docs = data?.docs ?? [];
  const working = docs.filter(
    (d) => d.status === "pending" || d.status === "indexing",
  ).length;
  return (
    <div className="flex flex-col gap-10">
      <section className={panel} aria-label={t("파일", "Files")}>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="m-0 flex-1 text-[15px] font-medium text-ink">
            {t("파일", "Files")}
          </h2>
          <button
            type="button"
            className={btn.ghost}
            disabled={index.isPending}
            onClick={() => index.mutate({ spaceId: space.id })}
          >
            {index.isPending
              ? t("색인하는 중…", "Indexing…")
              : t("지금 색인", "Index now")}
          </button>
          <button
            type="button"
            className={btn.cta}
            disabled={upload.isPending}
            onClick={() => picker.current?.click()}
          >
            <PlusIcon size={14} />
            {upload.isPending
              ? t("올리는 중…", "Uploading…")
              : t("파일 올리기", "Upload files")}
          </button>
          <input
            ref={picker}
            type="file"
            multiple
            accept={ACCEPT}
            aria-label={t("올릴 파일", "Files to upload")}
            className="hidden"
            onChange={(e) => {
              const files = [...(e.target.files ?? [])];
              e.target.value = "";
              if (files.length) upload.mutate(files);
            }}
          />
        </div>
        <p className="m-0 text-[12px] text-meta">
          {t(
            `PDF·DOCX·PPTX·XLSX·Markdown·TXT. 이 Mac 안에서 읽고 색인해요${working > 0 ? ` · ${working}개 색인 대기 중` : ""}.`,
            `PDF, DOCX, PPTX, XLSX, Markdown or TXT, read and indexed on this Mac.${working > 0 ? ` ${working} ${working === 1 ? "file" : "files"} left to index.` : ""}`,
          )}
        </p>
        <ErrorText error={error ?? upload.error ?? index.error} />
        {docs.length === 0 ? (
          <Empty>
            {isPending
              ? t("불러오는 중…", "Loading…")
              : t(
                  "아직 자료가 없어요. 파일을 올리거나 폴더를 연결해 보세요.",
                  "No files yet. Upload some or connect a folder.",
                )}
          </Empty>
        ) : (
          <ul className="m-0 flex list-none flex-col p-0">
            {docs.map((d) => (
              <DocRow key={d.id} doc={d} />
            ))}
          </ul>
        )}
      </section>
      <Search space={space} />
      <Folders space={space} />
    </div>
  );
}
