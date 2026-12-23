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
import { CloseIcon, PlusIcon } from "../icons";
import { showToast } from "../toast";
import { btn, Chip, Empty, ErrorText, field } from "../ui";

const panel = "flex flex-col gap-3";
const inline = field.replace("w-full ", "");
const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.md,.markdown,.txt";

const SOURCE: Record<KnowledgeDoc["source_type"], string> = {
  upload: "업로드",
  linked_folder: "연결 폴더",
  obsidian: "옵시디언",
};

const STATUS: Record<KnowledgeDoc["status"], string> = {
  pending: "대기",
  indexing: "색인 중",
  ready: "완료",
  error: "오류",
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
  const parts = [`조각 ${doc.chunk_count}개`];
  if (doc.page_count) parts.push(`${doc.page_count}쪽`);
  if (doc.parser) parts.push(doc.parser);
  if (doc.status === "ready" && !doc.embed_model) parts.push("글자 검색만");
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
            aria-label={`${doc.title} 지우기`}
            className={`${btn.icon} row-tools`}
            disabled={remove.isPending}
            onClick={() => {
              setGone(true);
              showToast({
                text: "자료를 지웠어요",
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
    hit.page ? `${hit.page}쪽` : null,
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
            <Chip key={m}>{m === "lexical" ? "글자" : "의미"}</Chip>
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
    <section className={panel} aria-label="자료 검색">
      <h2 className="m-0 text-[15px] font-medium text-ink">자료 검색</h2>
      <form className="flex flex-wrap items-center gap-3" onSubmit={submit}>
        <input
          aria-label="자료에서 찾을 내용"
          className={`${inline} min-w-0 flex-1`}
          placeholder="예: 라운드 로빈 스케줄링"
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
          이 스페이스만
        </label>
        <button type="submit" className={btn.outline} disabled={!text.trim()}>
          찾기
        </button>
      </form>
      <ErrorText error={search.error} />
      {query &&
        search.isSuccess &&
        (search.data.length === 0 ? (
          <Empty>찾은 내용이 없어요.</Empty>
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
    <section className={panel} aria-label="연결한 폴더">
      <h2 className="m-0 text-[15px] font-medium text-ink">연결한 폴더</h2>
      <p className="m-0 text-[12px] text-meta">
        이 Mac의 폴더를 읽기 전용으로 색인해요. 파일이 바뀌면 다시 색인해요.
      </p>
      <form className="flex flex-wrap items-center gap-3" onSubmit={submit}>
        <input
          aria-label="연결할 폴더 경로"
          className={`${inline} min-w-0 flex-1 font-mono text-[13.5px]`}
          placeholder="/Users/나/Documents/강의자료"
          value={path}
          onChange={(e) => setPath(e.target.value)}
        />
        <button
          type="submit"
          className={btn.outline}
          disabled={!path.trim() || link.isPending}
        >
          연결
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
                연결 해제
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
      <section className={panel} aria-label="파일">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="m-0 flex-1 text-[15px] font-medium text-ink">파일</h2>
          <button
            type="button"
            className={btn.ghost}
            disabled={index.isPending}
            onClick={() => index.mutate({ spaceId: space.id })}
          >
            {index.isPending ? "색인하는 중…" : "지금 색인"}
          </button>
          <button
            type="button"
            className={btn.cta}
            disabled={upload.isPending}
            onClick={() => picker.current?.click()}
          >
            <PlusIcon size={14} />
            {upload.isPending ? "올리는 중…" : "파일 올리기"}
          </button>
          <input
            ref={picker}
            type="file"
            multiple
            accept={ACCEPT}
            aria-label="올릴 파일"
            className="hidden"
            onChange={(e) => {
              const files = [...(e.target.files ?? [])];
              e.target.value = "";
              if (files.length) upload.mutate(files);
            }}
          />
        </div>
        <p className="m-0 text-[12px] text-meta">
          PDF·DOCX·PPTX·XLSX·Markdown·TXT. 이 Mac 안에서 읽고 색인해요
          {working > 0 ? ` · ${working}개 색인 대기 중` : ""}.
        </p>
        <ErrorText error={error ?? upload.error ?? index.error} />
        {docs.length === 0 ? (
          <Empty>
            {isPending
              ? "불러오는 중…"
              : "아직 자료가 없어요. 파일을 올리거나 폴더를 연결해 보세요."}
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
