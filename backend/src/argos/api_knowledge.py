"""Knowledge API: a space's documents (uploads, linked folders), the Obsidian vault and
the embedding model (Settings), indexing now, and search with citations."""

import asyncio
import contextlib
import os
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select

from argos import knowledge, mlx_embed, services
from argos.api import USER, HubDep, Session
from argos.knowledge import Knowledge, allowed_folder, inside, safe_upload_name, uploads_dir
from argos.models import KnowledgeDoc, KnowledgeSource, ModelProvider, Space, new_id
from argos.parsers import docling_available
from argos.schemas import (
    Citation,
    FolderIn,
    IndexReport,
    KnowledgeConfig,
    KnowledgeDocOut,
    KnowledgeSettingsOut,
    KnowledgeSourceOut,
    KnowledgeStatus,
    MlxEmbeddingModelOut,
    MlxEmbeddingsOut,
    ObsidianIn,
    SpaceKnowledgeOut,
)

router = APIRouter(prefix="/api/v1")


def _knowledge(request: Request) -> Knowledge:
    return request.app.state.knowledge


KnowledgeDep = Annotated[Knowledge, Depends(_knowledge)]


async def _space(session: Session, space_id: str) -> Space:
    space = await session.get(Space, space_id)
    if space is None:
        raise services.NotFoundError(f"space {space_id} not found")
    return space


@router.get("/spaces/{space_id}/knowledge")
async def space_knowledge(space_id: str, session: Session) -> SpaceKnowledgeOut:
    await _space(session, space_id)
    docs = await session.scalars(
        select(KnowledgeDoc)
        .where(KnowledgeDoc.space_id == space_id)
        .order_by(KnowledgeDoc.source_type, KnowledgeDoc.rel_path)
    )
    sources = await session.scalars(
        select(KnowledgeSource)
        .where(KnowledgeSource.space_id == space_id)
        .order_by(KnowledgeSource.created_at)
    )
    return SpaceKnowledgeOut(
        docs=[KnowledgeDocOut.model_validate(d) for d in docs],
        sources=[KnowledgeSourceOut.model_validate(s) for s in sources],
    )


# Uploads -------------------------------------------------------------------------------------

_BINARY_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}


def _claim(folder: Path, name: str, tmp: Path) -> Path:
    """Moves the finished upload to `name`, or "name (2)" … if taken: never overwrites
    (os.link fails on an existing file, atomically)."""
    stem, suffix = Path(name).stem, Path(name).suffix
    for n in range(1, 1000):
        target = folder / (name if n == 1 else f"{stem} ({n}){suffix}")
        try:
            os.link(tmp, target)
        except FileExistsError:
            continue
        tmp.unlink()
        return target
    raise services.ConflictError("too many files with this name", "duplicate")


@router.post("/spaces/{space_id}/files", status_code=201, openapi_extra=_BINARY_BODY)
async def upload_file(
    space_id: str,
    request: Request,
    session: Session,
    hub: HubDep,
    engine: KnowledgeDep,
    name: Annotated[str, Query(min_length=1, max_length=200)],
) -> KnowledgeDocOut:
    """The raw file is the request body, its name the `name` query (a plain file name)."""
    await _space(session, space_id)
    settings = request.app.state.settings
    name = safe_upload_name(name)
    folder = uploads_dir(settings, space_id)
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    if not inside(folder, settings.data_dir):  # a symlinked uploads folder
        raise services.ForbiddenError("the uploads folder leaves Argos's data", "file_path")
    folder = folder.resolve()
    limit = settings.knowledge_max_upload_mb * 1024 * 1024
    tmp = folder / f".upload-{new_id()}.part"  # hidden: the scanner skips it
    size = 0
    try:
        handle = await asyncio.to_thread(tmp.open, "xb")
        try:
            async for piece in request.stream():
                size += len(piece)
                if size > limit:
                    raise services.InvalidError("the file is too large", "file_too_large")
                await asyncio.to_thread(handle.write, piece)
        finally:
            await asyncio.to_thread(handle.close)
        target = await asyncio.to_thread(_claim, folder, name, tmp)
    except BaseException:
        with contextlib.suppress(OSError):
            await asyncio.shield(asyncio.to_thread(tmp.unlink, missing_ok=True))
        raise
    stat = await asyncio.to_thread(target.stat)
    data = {
        "space_id": space_id,
        "source_type": "upload",
        "path": str(target),
        "rel_path": target.name,
        "title": target.name,
        "size": stat.st_size,
        "mtime": stat.st_mtime,
        "status": "pending",
    }
    doc = await services.create(session, hub, KnowledgeDoc, data, USER)
    engine.kick()
    return KnowledgeDocOut.model_validate(doc)


@router.delete("/knowledge/docs/{doc_id}", status_code=204)
async def delete_doc(doc_id: str, request: Request, session: Session, hub: HubDep) -> Response:
    """Uploads only: a linked folder's files are the user's, unlink the folder instead."""
    doc = await session.get(KnowledgeDoc, doc_id)
    if doc is None:
        raise services.NotFoundError(f"document {doc_id} not found")
    if doc.source_type != "upload":
        raise services.ConflictError("only uploaded files can be deleted", "not_upload")
    path, folder = Path(doc.path), uploads_dir(request.app.state.settings, doc.space_id)
    # The file goes first: a file left behind would come back under a new id on the next
    # scan, so a failed unlink keeps the document and says so.
    if inside(path, folder):
        try:
            await asyncio.to_thread(path.unlink, missing_ok=True)
        except OSError as exc:
            raise services.ConflictError("the file could not be deleted", "file_delete") from exc
    with contextlib.suppress(services.NotFoundError):  # the watcher saw the file go first
        await knowledge.remove_doc(session, hub, doc_id, USER)
    return Response(status_code=204)


# Linked folders ------------------------------------------------------------------------------


@router.post("/spaces/{space_id}/folders", status_code=201)
async def link_folder(
    space_id: str,
    body: FolderIn,
    request: Request,
    session: Session,
    hub: HubDep,
    engine: KnowledgeDep,
) -> KnowledgeSourceOut:
    await _space(session, space_id)
    path = await asyncio.to_thread(allowed_folder, request.app.state.settings, body.path)
    data = {"space_id": space_id, "kind": "folder", "path": str(path)}
    source = await services.create(session, hub, KnowledgeSource, data, USER)
    engine.kick()
    return KnowledgeSourceOut.model_validate(source)


@router.delete("/knowledge/sources/{source_id}", status_code=204)
async def unlink_source(source_id: str, session: Session, hub: HubDep) -> Response:
    """The folder's documents leave the index; the files stay where they are."""
    if await session.get(KnowledgeSource, source_id) is None:
        raise services.NotFoundError(f"source {source_id} not found")
    await knowledge.remove_source(session, hub, source_id, USER)
    return Response(status_code=204)


# Settings ------------------------------------------------------------------------------------


async def _settings_out(session: Session, request: Request) -> KnowledgeSettingsOut:
    engine: Knowledge = request.app.state.knowledge
    chosen = await knowledge.config(session)
    obsidian = await session.scalar(
        select(KnowledgeSource).where(KnowledgeSource.kind == "obsidian")
    )
    if chosen.source == "off":
        embedder = "off"
    else:
        try:
            embedder = "ready" if await engine.embedder() is not None else "unavailable"
        except Exception:
            embedder = "unavailable"
    return KnowledgeSettingsOut(
        config=chosen,
        obsidian=KnowledgeSourceOut.model_validate(obsidian) if obsidian else None,
        status=KnowledgeStatus(
            docling=docling_available(),
            vector_backend="sqlite-vec" if await knowledge.vector_sql(session) else "python",
            embedder=embedder,  # type: ignore[arg-type]
            docs=await knowledge.doc_counts(session),
        ),
        mlx=_mlx_out(request),
    )


def _mlx_out(request: Request) -> MlxEmbeddingsOut:
    store: mlx_embed.MlxEmbeddings = request.app.state.mlx_embeddings
    models: list[MlxEmbeddingModelOut] = []
    for m in mlx_embed.CATALOG.values():
        job = store.job(m.key)
        models.append(
            MlxEmbeddingModelOut(
                key=m.key,
                label=m.label,
                repo=m.repo,
                size=m.size,
                dim=m.dim,
                license=m.license,
                note=m.note,
                state=store.state(m.key),
                job_id=job.id if job else None,
            )
        )
    return MlxEmbeddingsOut(unavailable=store.check(), models=models)


@router.get("/knowledge/settings")
async def get_knowledge_settings(session: Session, request: Request) -> KnowledgeSettingsOut:
    return await _settings_out(session, request)


@router.put("/knowledge/settings")
async def put_knowledge_settings(
    body: KnowledgeConfig, session: Session, hub: HubDep, request: Request, engine: KnowledgeDep
) -> KnowledgeSettingsOut:
    """The embedding model must run on this Mac or my network (fail closed). Another
    model (or none) re-indexes every document: vectors of two models are never compared."""
    store: mlx_embed.MlxEmbeddings = request.app.state.mlx_embeddings
    async with store.lock:  # a model being deleted cannot be selected meanwhile
        return await _save_knowledge_config(body, session, hub, request, engine)


async def _save_knowledge_config(
    body: KnowledgeConfig, session: Session, hub: HubDep, request: Request, engine: Knowledge
) -> KnowledgeSettingsOut:
    if body.source == "mlx":
        if not body.mlx_model or body.mlx_model not in mlx_embed.CATALOG:
            raise services.InvalidError("choose an in-app embedding model", "embed_model")
        if not mlx_embed.is_downloaded(request.app.state.settings, body.mlx_model):
            raise services.ConflictError("download the model first", "mlx_not_downloaded")
        body = KnowledgeConfig(source="mlx", mlx_model=body.mlx_model)
    elif body.source == "provider":
        if not body.embedding_provider_id:
            raise services.InvalidError("choose a model connection", "embed_provider")
        provider = await session.get(ModelProvider, body.embedding_provider_id)
        if provider is None:
            raise services.NotFoundError("model connection not found", "no_provider")
        if provider.kind not in ("ollama", "openai"):
            raise services.InvalidError("not an embeddings connection", "embed_provider")
        if not body.embedding_model:
            raise services.InvalidError("choose the embedding model", "embed_model")
        where = request.app.state.locality
        await where.refresh([provider])
        if where(provider, body.embedding_model) == "cloud":
            raise services.ForbiddenError("the embedding model must be local", "embed_cloud")
        body = KnowledgeConfig(
            source="provider",
            embedding_provider_id=body.embedding_provider_id,
            embedding_model=body.embedding_model,
        )
    else:
        body = KnowledgeConfig()
    before = await knowledge.config(session)
    await services.set_setting(session, hub, knowledge.SETTING, body.model_dump(), USER)
    if before != body:  # vectors of another model cannot be compared: re-embed all
        await engine.mark_pending()
        engine.kick()
    return await _settings_out(session, request)


@router.put("/knowledge/obsidian")
async def put_obsidian(
    body: ObsidianIn, session: Session, hub: HubDep, request: Request, engine: KnowledgeDep
) -> KnowledgeSettingsOut:
    """Links the vault (read only) to a space (default: the personal one); an empty path
    unlinks it."""
    current = await session.scalar(
        select(KnowledgeSource).where(KnowledgeSource.kind == "obsidian")
    )
    if body.path:
        path = await asyncio.to_thread(allowed_folder, request.app.state.settings, body.path)
        space_id = body.space_id or await session.scalar(
            select(Space.id).where(Space.kind == "personal").limit(1)
        )
        if space_id is None:
            raise services.NotFoundError("no space for the vault")
        await _space(session, space_id)
        if current is None or (current.path, current.space_id) != (str(path), space_id):
            if current is not None:
                await knowledge.remove_source(session, hub, current.id, USER)
            data = {"space_id": space_id, "kind": "obsidian", "path": str(path)}
            await services.create(session, hub, KnowledgeSource, data, USER)
            engine.kick()
    elif current is not None:
        await knowledge.remove_source(session, hub, current.id, USER)
    return await _settings_out(session, request)


# In-app MLX embedding models ---------------------------------------------------------------


@router.post("/knowledge/mlx-models/{key}/download")
async def download_mlx_model(key: str, session: Session, request: Request) -> KnowledgeSettingsOut:
    """Starts the "모델 받기" job (progress in /activity); already downloaded: nothing."""
    store: mlx_embed.MlxEmbeddings = request.app.state.mlx_embeddings
    async with store.lock:
        store.download(key)
    return await _settings_out(session, request)


@router.delete("/knowledge/mlx-models/{key}")
async def delete_mlx_model(key: str, session: Session, request: Request) -> KnowledgeSettingsOut:
    store: mlx_embed.MlxEmbeddings = request.app.state.mlx_embeddings
    async with store.lock:  # checked and removed with no selection in between
        chosen = await knowledge.config(session)
        if chosen.source == "mlx" and chosen.mlx_model == key:
            raise services.ConflictError("the model is in use: choose another first", "mlx_in_use")
        await store.delete(key)
    return await _settings_out(session, request)


# Index and search ----------------------------------------------------------------------------


@router.post("/knowledge/index")
async def index_now(
    engine: KnowledgeDep, force: bool = False, space_id: str | None = None
) -> IndexReport:
    """Scans every source and indexes what changed, now (waits for the "지식 색인" job).
    `force` re-indexes unchanged documents too (of `space_id`, or all)."""
    return await engine.run(force=force, space_id=space_id)


@router.get("/knowledge/search")
async def search_knowledge(
    session: Session,
    engine: KnowledgeDep,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    space_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[Citation]:
    """The user's own search: every space, private ones included."""
    vector = await engine.embed_query(q)
    return await knowledge.search(session, q, space_id=space_id, vector=vector, limit=limit)
