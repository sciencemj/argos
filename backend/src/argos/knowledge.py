"""The knowledge engine: local sources (each space's uploads, folders linked to a space,
the Obsidian vault) -> change detection -> parsing (parsers.py) -> chunks with a lexical
index (FTS5 trigram) and local embeddings -> hybrid search (Reciprocal Rank Fusion) with
citations (file · page/section).

- Sources are read only, never written (uploads are written by the upload API alone).
  A file is indexed only while its resolved path stays under its source's resolved root,
  so a symlink pointing out of a folder is skipped, at scan and again when it is read.
- Embeddings come only from a model on this Mac or my network (LocalityProbe, fail
  closed): private spaces' documents are embedded too. Without one, search is lexical.
- Cloud callers (cloud runs, MCP) never get a private space's chunks: the privacy filter is
  in the same SELECT that reads them.
- Document rows go through services (event_log, realtime); chunks and the FTS rows are
  derived data written beside them in the same transaction."""

import asyncio
import contextlib
import hashlib
import logging
import math
import os
import re
import stat
import struct
import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from sqlalchemy import CursorResult, delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import services
from argos.config import Settings
from argos.i18n import t
from argos.keychain import SecretStore, provider_key
from argos.models import (
    KnowledgeChunk,
    KnowledgeDoc,
    KnowledgeSource,
    ModelProvider,
    Space,
    new_id,
    utcnow,
)
from argos.parsers import SUFFIXES, DefaultParser, ParseError, Parser, chunk
from argos.providers import DEFAULT_URLS, LocalityProbe
from argos.schemas import Citation, IndexReport, KnowledgeConfig
from argos.supervisor import Job, JobSupervisor
from argos.ws import Hub

log = logging.getLogger(__name__)

SETTING = "knowledge"
SYSTEM = "system"
RRF_K = 60  # the usual Reciprocal Rank Fusion constant
BATCH_DOCS = 20  # documents per write transaction
BATCH_PAUSE = 0.05  # lets a writer waiting on the busy timeout in between
CANDIDATES = 50  # per search list, before fusion
NAMED = 3  # documents a search may add by title or heading: the rest is for the text itself
MAX_PARSE_BYTES = 200 * 1024 * 1024
SKIP_DIRS = frozenset({"node_modules", "__pycache__"})


# Embeddings ----------------------------------------------------------------------------------


class Embedder(Protocol):
    model: str

    # query: the text is a search query (some models want a different prefix for those).
    async def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]: ...


EmbedderFactory = Callable[[ModelProvider, str], Awaitable[Embedder]]
# A query's vector for search: (embedding model, vector), or None (lexical only).
QueryEmbed = Callable[[str], Awaitable[tuple[str, list[float]] | None]]


class OpenAIEmbedder:
    """Any OpenAI-compatible /v1/embeddings (Ollama, LM Studio, a llama.cpp server)."""

    def __init__(self, client: Any, model: str, batch: int = 32) -> None:
        self.client = client
        self.model = model
        self.batch = batch

    async def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        out: list[list[float]] = []
        for start in range(0, len(texts), self.batch):
            response = await self.client.embeddings.create(
                model=self.model, input=texts[start : start + self.batch]
            )
            out += [list(item.embedding) for item in response.data]
        return out


def make_embedder_factory(secrets: SecretStore) -> EmbedderFactory:
    async def build(provider: ModelProvider, model: str) -> Embedder:
        if provider.kind not in ("ollama", "openai"):
            raise services.InvalidError(
                "embeddings need an Ollama or OpenAI-compatible connection", "embed_provider"
            )
        from openai import AsyncOpenAI

        key = await secrets.get(provider_key(provider.id))
        client = AsyncOpenAI(  # the key is explicit; never the environment's
            api_key=key or "unused", base_url=provider.base_url or DEFAULT_URLS[provider.kind]
        )
        return OpenAIEmbedder(client, model)

    return build


def pack(vector: Sequence[float]) -> bytes:
    """float32 little-endian: sqlite-vec's vector blob format."""
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return 1.0 - dot / norm if norm else 1.0


async def config(session: AsyncSession) -> KnowledgeConfig:
    return KnowledgeConfig.model_validate(await services.get_setting(session, SETTING) or {})


# Paths ---------------------------------------------------------------------------------------


def uploads_dir(settings: Settings, space_id: str) -> Path:
    return settings.data_dir / "workspaces" / space_id / "uploads"


def safe_upload_name(name: str) -> str:
    """A plain file name: no folders, no hidden files, a supported type."""
    name = unicodedata.normalize("NFC", name).strip()
    bad = not name or len(name) > 200 or name in (".", "..") or name.startswith(".")
    if bad or any(c in name for c in "/\\\x00") or any(ord(c) < 32 for c in name):
        raise services.InvalidError(f"bad file name {name!r}", "file_name")
    if Path(name).suffix.lower() not in SUFFIXES:
        raise services.InvalidError(f"unsupported file type {name!r}", "file_type")
    return name


def inside(path: Path, root: Path) -> bool:
    """Whether `path`, symlinks resolved, is `root` or under it (root resolved too)."""
    try:
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def allowed_folder(settings: Settings, raw: str) -> Path:
    """A folder a space may link (or the vault): an existing directory under an allowed
    root, outside Argos's own data folder. Returned resolved."""
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise services.InvalidError("give the folder's full path", "folder_path")
    path = path.resolve()
    if not path.is_dir():
        raise services.InvalidError(f"no folder at {raw}", "folder_missing")
    roots = settings.knowledge_roots or [Path.home()]
    if not any(inside(path, root) for root in roots):
        raise services.ForbiddenError("the folder is outside the allowed roots", "folder_root")
    data = settings.data_dir.resolve()
    if inside(path, data) or inside(data, path):
        raise services.ForbiddenError("Argos's own data folder cannot be linked", "folder_data")
    return path


def checked_root(settings: Settings, source_type: str, root: Path) -> Path:
    """A source's folder re-checked where it is used (scan, index): it may have been
    swapped for a symlink, or the allowed roots changed, since it was linked. Returned
    resolved; ForbiddenError otherwise."""
    if source_type == "upload":
        if root.is_symlink() or not inside(root, settings.data_dir / "workspaces"):
            raise services.ForbiddenError("the uploads folder leaves Argos's data", "file_path")
        return root.resolve()
    resolved = allowed_folder(settings, str(root))
    if resolved != root:  # stored resolved when linked: a part of it is a link now
        raise services.ForbiddenError("the linked folder now points elsewhere", "folder_link")
    return resolved


def _open_under(folder: Path, path: Path) -> int:
    """A read descriptor of `path`, a regular file under `folder` (stored resolved),
    opened one component at a time from "/" without following any link: a folder or file
    swapped for a symlink after the checks fails here instead of being read."""
    try:
        rel = path.relative_to(folder)
    except ValueError as exc:
        raise ParseError("the file is outside its folder") from exc
    parts = [*folder.parts[1:], *rel.parts]
    if not rel.parts or any(p in ("", ".", "..") for p in parts):
        raise ParseError("the file is outside its folder")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            step = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = step
        # O_NONBLOCK: a FIFO put in its place does not hang the indexer.
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        found = os.open(parts[-1], flags, dir_fd=fd)
    except OSError as exc:
        raise ParseError("the file is gone, or a link now stands on its path") from exc
    finally:
        os.close(fd)
    info = os.fstat(found)
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_PARSE_BYTES:
        os.close(found)
        raise ParseError("not a regular file, or too large to index")
    return found


def snapshot_file(settings: Settings, source_type: str, root: Path, path: Path) -> tuple[Path, str]:
    """The document's file as checked: its folder re-checked (checked_root), the file
    opened without following links (_open_under) and those very bytes copied to a private
    file under data_dir/tmp that the parser reads. Returns (the copy, its SHA-256)."""
    folder = checked_root(settings, source_type, root)
    found = _open_under(folder, path)
    scratch = settings.data_dir / "tmp"
    name = f"index-{new_id()}{path.suffix.lower()}"
    digest = hashlib.sha256()
    size = 0
    with os.fdopen(found, "rb") as source:
        folder_fd = _scratch_dir(scratch)
        try:
            # Owner only, whatever the umask: the copy may be of a private 0600 file.
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
            written = os.open(name, flags, 0o600, dir_fd=folder_fd)
        except BaseException:
            os.close(folder_fd)
            raise
        try:
            os.fchmod(written, 0o600)
            with os.fdopen(written, "wb") as out:
                for block in iter(lambda: source.read(1 << 20), b""):
                    size += len(block)
                    if size > MAX_PARSE_BYTES:  # grew after fstat
                        raise ParseError("the file is too large to index")
                    digest.update(block)
                    out.write(block)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(name, dir_fd=folder_fd)
            raise
        finally:
            os.close(folder_fd)
    return scratch / name, digest.hexdigest()


def _clear_scratch(scratch: Path) -> None:
    """Remove index copies a stopped server left in data_dir/tmp, only inside that very
    folder (opened by _scratch_dir: a link there is skipped, never followed)."""
    try:
        folder_fd = _scratch_dir(scratch)
    except (ParseError, OSError) as exc:
        log.warning("index scratch folder not cleaned: %s", exc)
        return
    try:
        for name in os.listdir(folder_fd):
            if name.startswith("index-"):
                with contextlib.suppress(OSError):
                    os.unlink(name, dir_fd=folder_fd)
    finally:
        os.close(folder_fd)


def _scratch_dir(scratch: Path) -> int:
    """data_dir/tmp opened as a descriptor: created if missing, never through a link,
    ours, and owner-only (0700) whatever it was before."""
    scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(scratch, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:  # a link (ELOOP) or not a folder (ENOTDIR)
        raise ParseError(f"the index scratch folder {scratch} is not a plain folder") from exc
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise ParseError(f"the index scratch folder {scratch} belongs to another user")
        os.fchmod(fd, 0o700)
    except BaseException:
        os.close(fd)
        raise
    return fd


def list_files(root: Path, limit: int) -> dict[str, tuple[int, float]]:
    """Supported files under `root` (hidden files and folders skipped, symlinks leaving
    the root skipped): absolute path -> (size, mtime)."""
    root = root.resolve()
    found: dict[str, tuple[int, float]] = {}
    for directory, dirs, files in os.walk(root):  # does not follow directory symlinks
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(files):
            if name.startswith(".") or Path(name).suffix.lower() not in SUFFIXES:
                continue
            path = Path(directory) / name
            if path.is_symlink() or not inside(path, root) or not path.is_file():
                continue
            stat = path.stat()
            found[str(path)] = (stat.st_size, stat.st_mtime)
            if len(found) >= limit:
                return found
    return found


def checked_hash(folder: Path, path: Path) -> str:
    """SHA-256 of a file opened the way the indexer opens it (_open_under: no link
    followed, a regular file within the size cap)."""
    digest = hashlib.sha256()
    size = 0
    with os.fdopen(_open_under(folder, path), "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            size += len(block)
            if size > MAX_PARSE_BYTES:
                raise ParseError("the file is too large to index")
            digest.update(block)
    return digest.hexdigest()


@dataclass
class Source:
    space_id: str
    source_type: Literal["upload", "linked_folder", "obsidian"]
    source_id: str | None
    root: Path


# Writes --------------------------------------------------------------------------------------


async def _drop_chunks(session: AsyncSession, doc_id: str) -> None:
    await session.execute(
        text(
            "DELETE FROM knowledge_fts WHERE rowid IN "
            "(SELECT fts_rowid FROM knowledge_chunk WHERE doc_id = :doc_id)"
        ),
        {"doc_id": doc_id},
    )
    await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc_id))


async def remove_doc(session: AsyncSession, hub: Hub, doc_id: str, actor: str) -> None:
    """The document, its chunks and their FTS rows, in one transaction."""
    async with services.write_lock(session):
        await _drop_chunks(session, doc_id)
        await services.delete(session, hub, KnowledgeDoc, doc_id, actor)


async def remove_source(session: AsyncSession, hub: Hub, source_id: str, actor: str) -> None:
    """A linked folder (or the vault) and everything indexed from it; files untouched.
    Documents go in small transactions so other writers get their turn; the source goes
    with the last one, which also sweeps anything a scan added meanwhile."""
    while True:
        async with services.write_lock(session):
            docs = list(
                await session.scalars(
                    select(KnowledgeDoc.id)
                    .where(KnowledgeDoc.source_id == source_id)
                    .limit(BATCH_DOCS)
                )
            )
            for doc_id in docs:
                await _drop_chunks(session, doc_id)
                await services.delete(session, hub, KnowledgeDoc, doc_id, actor)
            if len(docs) < BATCH_DOCS:
                await services.delete(session, hub, KnowledgeSource, source_id, actor)
                return
        await asyncio.sleep(BATCH_PAUSE)


# The engine ----------------------------------------------------------------------------------


class Knowledge:
    """Owns the scan + index pass (one at a time, as a "지식 색인" job) and the watcher
    loop that runs it when kicked (upload, link, settings) or every scan interval."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        hub: Hub,
        supervisor: JobSupervisor,
        settings: Settings,
        embedder_factory: EmbedderFactory,
        where: LocalityProbe,
        parser: Parser | None = None,
        mlx_embedder: Callable[[str | None], Embedder | None] = lambda _key: None,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.hub = hub
        self.supervisor = supervisor
        self.settings = settings
        self.embedder_factory = embedder_factory
        self.where = where
        self.mlx_embedder = mlx_embedder
        self.parser: Parser = parser or DefaultParser()
        self._scan_lock = asyncio.Lock()
        self._index_lock = asyncio.Lock()
        self._kick = asyncio.Event()

    # Status ------------------------------------------------------------------------------

    async def embedder(self) -> Embedder | None:
        """The configured embedding model, if it is on and runs on this Mac or my network:
        an in-app MLX model (downloaded, and MLX runs here) or a local connection."""
        async with self.sessionmaker() as session:
            chosen = await config(session)
            if chosen.source == "mlx":
                return self.mlx_embedder(chosen.mlx_model)
            if (
                chosen.source != "provider"
                or not chosen.embedding_provider_id
                or not chosen.embedding_model
            ):
                return None
            provider = await session.get(ModelProvider, chosen.embedding_provider_id)
        if provider is None or not provider.enabled:
            return None
        await self.where.refresh([provider])
        if self.where(provider, chosen.embedding_model) == "cloud":
            log.warning("embedding model %s is not local; not used", chosen.embedding_model)
            return None
        return await self.embedder_factory(provider, chosen.embedding_model)

    async def embed_query(self, query: str) -> tuple[str, list[float]] | None:
        try:
            embedder = await self.embedder()
            if embedder is None:
                return None
            return embedder.model, (await embedder.embed([query], query=True))[0]
        except Exception as exc:  # search goes on lexically
            log.warning("query embedding failed: %s", exc)
            return None

    # Passes ------------------------------------------------------------------------------

    def kick(self) -> None:
        """Ask the watcher for a pass soon (uploads, links, settings changes)."""
        self._kick.set()

    async def run(self, force: bool = False, space_id: str | None = None) -> IndexReport:
        """Scans every source, then indexes what is pending as a "지식 색인" job (only
        when there is something to index, so quiet scans leave no job behind), waited for.
        `force`: re-index every document (of `space_id`, or all), e.g. after a model
        change. A cancelled caller leaves the job running."""
        if force:
            await self.mark_pending(space_id)
        report = IndexReport()
        async with self._scan_lock:
            for source in await self._sources():
                await self._scan(source, report)
        async with self.sessionmaker() as session:
            pending = await session.scalar(
                # "indexing" too: another pass holds them; this job then waits for it
                select(KnowledgeDoc.id)
                .where(KnowledgeDoc.status.in_(("pending", "indexing")))
                .limit(1)
            )
        if pending is None:
            return report
        holder: list[Job] = []
        job = self.supervisor.start(
            t("지식 색인", "Knowledge indexing"), self._index_job(report, holder), kind="indexing"
        )
        holder.append(job)
        return await asyncio.shield(job.task)

    async def mark_pending(self, space_id: str | None = None) -> None:
        """Every document (of a space) waits to be indexed again, a batch at a time."""
        async with self.sessionmaker() as session:
            query = select(KnowledgeDoc.id).where(KnowledgeDoc.status != "pending")
            if space_id:
                query = query.where(KnowledgeDoc.space_id == space_id)
            ids = list(await session.scalars(query))
        for start in range(0, len(ids), BATCH_DOCS):
            batch = ids[start : start + BATCH_DOCS]
            async with self.sessionmaker() as session, services.write_lock(session):
                found = select(KnowledgeDoc.id).where(KnowledgeDoc.id.in_(batch))
                for doc_id in list(await session.scalars(found)):
                    changes = {"status": "pending", "error": None}
                    await services.update(session, self.hub, KnowledgeDoc, doc_id, changes, SYSTEM)
            await asyncio.sleep(BATCH_PAUSE)

    async def loop(self) -> None:
        """The watcher: a pass when kicked, else every knowledge_scan_interval seconds."""
        await self.recover()
        interval = self.settings.knowledge_scan_interval or None
        self._kick.set()  # a first pass at start: files may have changed while closed
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._kick.wait(), interval)
            self._kick.clear()
            try:
                await self.run()
            except Exception:
                log.exception("knowledge pass failed")

    async def recover(self) -> None:
        """A document left "indexing" by a stopped server goes back to pending (and its
        file copy, if any, goes)."""
        await asyncio.to_thread(_clear_scratch, self.settings.data_dir / "tmp")
        async with self.sessionmaker() as session, services.write_lock(session):
            stuck = await session.scalars(
                select(KnowledgeDoc.id).where(KnowledgeDoc.status == "indexing")
            )
            for doc_id in list(stuck):
                await services.update(
                    session, self.hub, KnowledgeDoc, doc_id, {"status": "pending"}, SYSTEM
                )

    async def _index_job(self, report: IndexReport, holder: list[Job]) -> IndexReport:
        def note(line: str) -> None:
            if holder:
                self.supervisor.note(holder[0], line)

        async with self._index_lock:  # one indexer at a time; a second finds less to do
            note(
                t(
                    f"찾음: 새 {report.added} · 바뀜 {report.changed} · 지움 {report.removed}",
                    f"Found: {report.added} new · {report.changed} changed · "
                    f"{report.removed} removed",
                )
            )
            await self._index_pending(report, note)
            note(
                t(
                    f"끝: 색인 {report.indexed} · 실패 {report.failed}",
                    f"Done: {report.indexed} indexed · {report.failed} failed",
                )
            )
        return report

    async def _sources(self) -> list[Source]:
        workspaces = self.settings.data_dir / "workspaces"
        async with self.sessionmaker() as session:
            rows = list(await session.scalars(select(KnowledgeSource)))
            space_ids = set(await session.scalars(select(Space.id)))
        sources = [
            Source(space_id, "upload", None, uploads_dir(self.settings, space_id))
            for space_id in sorted(space_ids)
            if await asyncio.to_thread(uploads_dir(self.settings, space_id).is_dir)
        ]
        if not inside(workspaces, self.settings.data_dir):  # a symlinked workspaces folder
            sources = []
        kinds: dict[str, Literal["linked_folder", "obsidian"]] = {
            "folder": "linked_folder",
            "obsidian": "obsidian",
        }
        sources += [Source(r.space_id, kinds[r.kind], r.id, Path(r.path)) for r in rows]
        return sources

    async def _scan(self, source: Source, report: IndexReport) -> None:
        if not await asyncio.to_thread(source.root.is_dir):
            # An unmounted drive or a moved vault: keep what was indexed, note it.
            log.info("knowledge source missing: %s", source.root)
            return
        try:
            root = await asyncio.to_thread(
                checked_root, self.settings, source.source_type, source.root
            )
        except services.KernelError as exc:
            log.warning("knowledge source refused: %s (%s)", source.root, exc)
            return
        files = await asyncio.to_thread(list_files, root, self.settings.knowledge_max_files)
        async with self.sessionmaker() as session:
            query = select(KnowledgeDoc).where(KnowledgeDoc.space_id == source.space_id)
            if source.source_id is None:
                query = query.where(KnowledgeDoc.source_type == "upload")
            else:
                query = query.where(KnowledgeDoc.source_id == source.source_id)
            docs = {d.path: d for d in await session.scalars(query)}
            for path, (size, mtime) in files.items():
                doc = docs.get(path)
                if doc is None:
                    data = {
                        "space_id": source.space_id,
                        "source_type": source.source_type,
                        "source_id": source.source_id,
                        "path": path,
                        "rel_path": str(Path(path).relative_to(root)),
                        "title": Path(path).name,
                        "size": size,
                        "mtime": mtime,
                        "status": "pending",
                    }
                    await services.create(session, self.hub, KnowledgeDoc, data, SYSTEM)
                    report.added += 1
                elif (doc.size, doc.mtime) != (size, mtime):
                    changes: dict[str, Any] = {"size": size, "mtime": mtime}
                    try:
                        digest = await asyncio.to_thread(checked_hash, root, Path(path))
                    except ParseError:  # a link or a non-file there now: indexing records it
                        digest = None
                    except OSError:
                        continue
                    if digest is None or digest != doc.content_hash:  # touched, same: skip
                        changes |= {"status": "pending", "error": None}
                        report.changed += 1
                    await services.update(session, self.hub, KnowledgeDoc, doc.id, changes, SYSTEM)
            for path, doc in docs.items():
                if path not in files:
                    await remove_doc(session, self.hub, doc.id, SYSTEM)
                    report.removed += 1

    async def _index_pending(self, report: IndexReport, note: Callable[[str], None]) -> None:
        async with self.sessionmaker() as session:
            pending = list(
                await session.scalars(
                    select(KnowledgeDoc)
                    .where(KnowledgeDoc.status == "pending")
                    .order_by(KnowledgeDoc.created_at)
                )
            )
            roots = {s.id: Path(s.path) for s in await session.scalars(select(KnowledgeSource))}
            snapshot = await config(session)  # the embedding setting this pass works for
        if not pending:
            return
        try:
            embedder = await self.embedder()
        except Exception as exc:
            log.warning("embedding model unavailable: %s", exc)
            embedder = None
        if embedder is not None:
            try:  # one probe: a model that cannot load (MLX missing) fails every document
                await embedder.embed(["probe"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("embedding model failed: %s", exc)
                why = str(exc)[:120]
                note(
                    t(
                        f"임베딩 모델을 쓸 수 없음 ({why}): 글자 검색만 색인",
                        f"Can't use the embedding model ({why}): indexing for text search only",
                    )
                )
                embedder = None
        else:
            note(
                t(
                    "임베딩 모델 없음: 글자 검색만 색인",
                    "No embedding model: indexing for text search only",
                )
            )
        for number, doc in enumerate(pending, start=1):
            async with self.sessionmaker() as session:
                if await config(session) != snapshot:
                    note(
                        t(
                            "임베딩 설정이 바뀜: 남은 문서는 새 설정으로 다시 색인",
                            "Embedding settings changed: re-indexing the remaining documents "
                            "with the new settings",
                        )
                    )
                    break
            root = (
                uploads_dir(self.settings, doc.space_id)
                if doc.source_id is None
                else roots.get(doc.source_id)
            )
            ok = await self._index_one(doc, root, embedder, snapshot)
            if ok is None:
                continue  # removed meanwhile
            report.indexed += ok
            report.failed += not ok
            outcome = t("완료", "done") if ok else t("실패", "failed")
            note(f"{number}/{len(pending)} {doc.rel_path} · {outcome}")

    async def _index_one(
        self,
        doc: KnowledgeDoc,
        root: Path | None,
        embedder: Embedder | None,
        snapshot: KnowledgeConfig,
    ) -> bool | None:
        """True when indexed, False on an error (recorded on the document), None when
        the document is gone or changed meanwhile (its newer version is indexed later)."""
        try:
            async with self.sessionmaker() as session:
                await services.update(
                    session, self.hub, KnowledgeDoc, doc.id, {"status": "indexing"}, SYSTEM
                )
        except services.NotFoundError:
            return None
        path = Path(doc.path)
        try:
            if root is None:
                raise ParseError("the file's folder is gone")
            copy, digest = await asyncio.to_thread(
                snapshot_file, self.settings, doc.source_type, root, path
            )
            try:
                parsed = await asyncio.to_thread(self.parser.parse, copy)
            finally:
                await asyncio.to_thread(copy.unlink, True)
            pieces = chunk(parsed.sections)
            vectors: list[list[float]] | None = None
            if embedder is not None and pieces:
                vectors = await embedder.embed([p.content for p in pieces])
                if len(vectors) != len(pieces):
                    raise ParseError("the embedding model returned the wrong number of vectors")
                if len({len(v) for v in vectors}) != 1:  # one dimension per document
                    raise ParseError("the embedding model returned vectors of mixed sizes")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = str(exc)[:500] or type(exc).__name__
            async with self.sessionmaker() as session, services.write_lock(session):
                if not await self._still_wanted(session, doc.id, snapshot):
                    return None
                changes = {"status": "error", "error": message}
                await services.update(session, self.hub, KnowledgeDoc, doc.id, changes, SYSTEM)
            return False
        async with self.sessionmaker() as session, services.write_lock(session):
            if not await self._still_wanted(session, doc.id, snapshot):
                return None
            await _drop_chunks(session, doc.id)
            rows = [
                KnowledgeChunk(
                    doc_id=doc.id,
                    chunk_index=i,
                    content=p.content,
                    page=p.page,
                    section=(p.section or "")[:500] or None,
                    token_count=p.token_count,
                    embedding=pack(vectors[i]) if vectors else None,
                    embed_dim=len(vectors[i]) if vectors else None,
                )
                for i, p in enumerate(pieces)
            ]
            session.add_all(rows)
            await session.flush()
            for row in rows:
                result = await session.execute(
                    text("INSERT INTO knowledge_fts (content, chunk_id) VALUES (:c, :id)"),
                    {"c": row.content, "id": row.id},
                )
                row.fts_rowid = cast("CursorResult[Any]", result).lastrowid
            changes = {
                "status": "ready",
                "error": None,
                "content_hash": digest,
                "parser": parsed.parser,
                "chunk_count": len(rows),
                "page_count": parsed.page_count,
                "embed_model": embedder.model if vectors and embedder else None,
                "indexed_at": utcnow(),
            }
            await services.update(session, self.hub, KnowledgeDoc, doc.id, changes, SYSTEM)
        return True

    async def _still_wanted(
        self, session: AsyncSession, doc_id: str, snapshot: KnowledgeConfig
    ) -> bool:
        """Whether this pass's result may be written (inside the write lock): the document
        exists, nothing (a rescan that saw it change, a forced re-index) made it pending
        again, and the embedding setting is still the one it was embedded for (else it
        waits for the next pass, with the new model)."""
        status = await session.scalar(select(KnowledgeDoc.status).where(KnowledgeDoc.id == doc_id))
        if status != "indexing":
            return False
        if await config(session) != snapshot:
            changes = {"status": "pending", "error": None}
            await services.update(session, self.hub, KnowledgeDoc, doc_id, changes, SYSTEM)
            return False
        return True


# Search --------------------------------------------------------------------------------------

_vector_sql: bool | None = None


async def vector_sql(session: AsyncSession) -> bool:
    """Whether sqlite-vec is loaded (db._load_sqlite_vec); else distances in Python."""
    global _vector_sql
    if _vector_sql is None:
        try:
            await session.execute(text("SELECT vec_version()"))
            _vector_sql = True
        except Exception:
            _vector_sql = False
    return _vector_sql


def fts_query(query: str) -> str | None:
    """An FTS5 MATCH expression: any of the words (3+ characters; trigram's minimum),
    each quoted so FTS syntax in the query is plain text. None when no word is long enough."""
    words = [w for w in re.findall(r"\w+", query) if len(w) >= 3]
    if not words:
        return None
    return " OR ".join('"' + w.replace('"', '""') + '"' for w in dict.fromkeys(words))


def like_words(query: str) -> list[str]:
    """The words to match with LIKE when the query has a two-character word FTS cannot see
    (most Korean keywords: 과제, 시험; acronyms: OS), else none. Lowercase "of", "is" do
    not count."""
    words = list(dict.fromkeys(re.findall(r"\w+", query)))
    short = [w for w in words if len(w) == 2 and (not w.isascii() or w.isupper())]
    return [w for w in words if len(w) >= 3 or w in short] if short else []


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def _by_name(
    session: AsyncSession, words: Sequence[str], joins: str, where: str, params: dict[str, Any]
) -> list[str]:
    """Documents whose title (without the file ending) or a heading has at least half of the
    words, most words first: one chunk of each, the one whose heading fits best. Read from the
    documents themselves, so a renamed one is found by its new title only."""
    # shortcut: scans every chunk (about 0.1 s for 20,000); index the names if a library
    # outgrows this.
    stem = "rtrim(d.title, replace(d.title, '.', ''))"  # up to the last dot
    binds: dict[str, Any] = {**params, "need": len(words), "named": NAMED}
    anywhere: list[str] = []
    heading: list[str] = []
    for i, word in enumerate(words):
        # macOS may keep a file name decomposed (NFD), so both forms are looked for.
        forms = {unicodedata.normalize(form, word) for form in ("NFC", "NFD")}
        keys = [f"n{i}_{j}" for j in range(len(forms))]
        binds |= {key: _like(form) for key, form in zip(keys, forms, strict=True)}
        title = " OR ".join(f"{stem} LIKE :{key} ESCAPE '\\'" for key in keys)
        section = " OR ".join(f"ifnull(c.section, '') LIKE :{key} ESCAPE '\\'" for key in keys)
        anywhere.append(f"({title} OR {section})")
        heading.append(f"({section})")
    rows = await session.execute(
        text(
            f"SELECT id FROM (SELECT id, hits, size, ROW_NUMBER() OVER ("
            f"PARTITION BY doc_id ORDER BY hits DESC, headed DESC, chunk_index) AS place FROM ("
            f"SELECT c.id, c.doc_id, c.chunk_index, length(d.title) AS size, "
            f"{' + '.join(anywhere)} AS hits, {' + '.join(heading)} AS headed "
            f"{joins} WHERE {where}) WHERE hits > 0 AND hits * 2 >= :need) "
            f"WHERE place = 1 ORDER BY hits DESC, size, id LIMIT :named"
        ),
        binds,
    )
    return [r[0] for r in rows]


def rrf(*rankings: Sequence[str], k: int = RRF_K) -> dict[str, float]:
    """Reciprocal Rank Fusion: each list adds 1 / (k + rank) for the ids it ranks."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


def _filters(space_id: str | None, cloud: bool) -> tuple[str, dict[str, Any]]:
    """WHERE parts shared by both searches: ready documents, the space, and for cloud
    callers public spaces only (in the reading query itself)."""
    where = ["d.status = 'ready'"]
    params: dict[str, Any] = {}
    if space_id:
        where.append("d.space_id = :space_id")
        params["space_id"] = space_id
    if cloud:
        where.append("s.private = 0")
    return " AND ".join(where), params


def _snippet(content: str, query: str, width: int = 280) -> str:
    lowered = content.lower()
    hits = [lowered.find(w.lower()) for w in re.findall(r"\w+", query)]
    at = min((h for h in hits if h >= 0), default=0)
    start = max(0, at - width // 3)
    piece = content[start : start + width].strip()
    return ("…" if start else "") + piece + ("…" if start + width < len(content) else "")


async def search(
    session: AsyncSession,
    query: str,
    *,
    space_id: str | None = None,
    cloud: bool = False,
    vector: tuple[str, list[float]] | None = None,
    limit: int = 8,
) -> list[Citation]:
    """Hybrid search: FTS5 trigram (bm25) and, with `vector`, embeddings of the same
    model (cosine), fused with RRF, and titles and headings as a short list of their own.
    Two-character words are matched with LIKE."""
    where, params = _filters(space_id, cloud)
    joins = (
        "FROM knowledge_chunk c JOIN knowledge_doc d ON d.id = c.doc_id "
        "JOIN space s ON s.id = d.space_id"
    )
    lexical: list[str] = []
    words = like_words(query)
    match = fts_query(query)
    if words:
        # shortcut: scans every chunk and ranks by the number of words found, not bm25;
        # use a bigram index if a library outgrows this.
        tests = [f"(c.content LIKE :w{i} ESCAPE '\\')" for i in range(len(words))]
        rows = await session.execute(
            text(
                f"SELECT c.id {joins} WHERE ({' OR '.join(tests)}) AND {where} "
                f"ORDER BY {' + '.join(tests)} DESC, length(c.content) LIMIT {CANDIDATES}"
            ),
            {**params, **{f"w{i}": _like(w) for i, w in enumerate(words)}},
        )
        lexical = [r[0] for r in rows]
    elif match:
        rows = await session.execute(
            text(
                f"SELECT c.id FROM knowledge_fts f JOIN knowledge_chunk c ON c.id = f.chunk_id "
                f"JOIN knowledge_doc d ON d.id = c.doc_id JOIN space s ON s.id = d.space_id "
                f"WHERE knowledge_fts MATCH :match AND {where} "
                f"ORDER BY bm25(knowledge_fts) LIMIT {CANDIDATES}"
            ),
            {**params, "match": match},
        )
        lexical = [r[0] for r in rows]
    elif query.strip():
        rows = await session.execute(
            text(
                f"SELECT c.id {joins} WHERE c.content LIKE :like ESCAPE '\\' AND {where} "
                f"LIMIT {CANDIDATES}"
            ),
            {**params, "like": _like(query.strip())},
        )
        lexical = [r[0] for r in rows]
    names = words or re.findall(r"\w{3,}", query) or [query.strip()]
    named: list[str] = []
    if query.strip():
        named = await _by_name(session, list(dict.fromkeys(names)), joins, where, params)
    semantic: list[str] = []
    if vector is not None:
        model, values = vector
        vparams = {**params, "model": model, "dim": len(values)}
        base = (
            f"{joins} WHERE c.embedding IS NOT NULL AND c.embed_dim = :dim "
            f"AND d.embed_model = :model AND {where}"
        )
        if await vector_sql(session):
            rows = await session.execute(
                text(
                    f"SELECT c.id, vec_distance_cosine(c.embedding, :v) AS dist {base} "
                    f"ORDER BY dist LIMIT {CANDIDATES}"
                ),
                {**vparams, "v": pack(values)},
            )
            semantic = [r[0] for r in rows]
        else:  # shortcut: brute force in Python; fine for a personal library
            rows = await session.execute(text(f"SELECT c.id, c.embedding {base}"), vparams)
            scored = sorted((cosine_distance(values, unpack(r[1])), r[0]) for r in rows)
            semantic = [cid for _, cid in scored[:CANDIDATES]]
    scores = rrf(lexical, semantic, named)
    top = sorted(scores, key=lambda cid: -scores[cid])[:limit]
    if not top:
        return []
    # The filters again in the query that reads what is returned: a space made private
    # (or a document changed) since the candidates were found is left out.
    rows = (
        select(KnowledgeChunk, KnowledgeDoc)
        .join(KnowledgeDoc, KnowledgeDoc.id == KnowledgeChunk.doc_id)
        .join(Space, Space.id == KnowledgeDoc.space_id)
        .where(KnowledgeChunk.id.in_(top), KnowledgeDoc.status == "ready")
    )
    if space_id:
        rows = rows.where(KnowledgeDoc.space_id == space_id)
    if cloud:
        rows = rows.where(Space.private.is_(False))
    found = {c.id: (c, d) for c, d in await session.execute(rows)}
    lex, sem = {*lexical, *named}, set(semantic)
    out: list[Citation] = []
    for cid in top:
        if cid not in found:
            continue
        c, d = found[cid]
        matched: list[Literal["lexical", "semantic"]] = [
            *(["lexical"] if cid in lex else []),
            *(["semantic"] if cid in sem else []),
        ]
        out.append(
            Citation(
                doc_id=d.id,
                chunk_id=c.id,
                space_id=d.space_id,
                title=d.title,
                rel_path=d.rel_path,
                source_type=d.source_type,  # type: ignore[arg-type]
                page=c.page,
                section=c.section,
                snippet=_snippet(c.content, query),
                score=round(scores[cid], 6),
                matched=matched,
            )
        )
    return out


async def doc_counts(session: AsyncSession) -> dict[str, int]:
    rows = await session.execute(text("SELECT status, COUNT(*) FROM knowledge_doc GROUP BY status"))
    return {str(r[0]): int(r[1]) for r in rows}
