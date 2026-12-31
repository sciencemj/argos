"""Changing where the in-app models live (Settings → 앱 안 MLX 모델 → 저장 위치): only
switch, or move the downloaded models there first.

- The folder must be absolute, there (the default is made when missing), writable, and
  neither inside the current models folder nor around it.
- Refused while a model downloads, a model runs or another move is going; the loaded
  model is unloaded first. No database write lock is held: the pick is a file
  (`ModelsLocation`).
- Moving is a "모델 옮기기" job (kind `move`, progress as `done`/`total`). Only the complete
  catalog downloads move, and of each only the files its manifest lists: nothing else in
  either folder is touched. Each model is staged in a hidden `.moving-<key>` folder of
  the new place (hard links on the same volume, else copied, sizes and weight checksums
  checked again), then renamed into place. A model already there as the same complete
  download is used as it is; any other existing folder of that name stops the move,
  nothing is overwritten. Only when every model is in place does the location switch,
  then each model's old files go, only after its new copy is checked again, file by file
  against the checksums, and proven to be other files than the old ones (a link from the
  new place to the old one would otherwise lose the only copy). A failure or cancel
  before the switch leaves the old place as it was and removes what this move made; a
  quit leaves at most copies behind. Only files Argos can prove it made are removed
  (`owned_files`, marked working folders).
- Not while a model is deleted, its download started or put to use (their store locks):
  a delete waiting on the database must not land in the new place."""

import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from argos import services
from argos.i18n import t
from argos.mlx_models import (
    MANIFEST,
    SCRATCH_MARK,
    Entry,
    MlxDownloads,
    ModelsLocation,
    is_complete,
    linked,
    make_scratch,
    owned_files,
    remove_owned,
    remove_scratch,
)
from argos.runtime import LLMError, MlxLocalRuntime
from argos.supervisor import Job, JobSupervisor

STAGING = ".moving-"
CHUNK = 1 << 20


@dataclass(frozen=True)
class Item:
    entry: Entry
    src: Path
    dst: Path
    copy: bool  # False: the new place already holds the same complete download


def target_of(location: ModelsLocation, raw: str | None) -> Path:
    """The folder asked for: None or blank is the default."""
    if raw is None or not raw.strip():
        return location.default
    path = Path(raw.strip()).expanduser()
    if not path.is_absolute():
        raise services.InvalidError("give the folder's full path", "models_path_relative")
    return Path(os.path.normpath(path))


def check_target(location: ModelsLocation, target: Path) -> None:
    current = location.path
    if same_place(target, current, nested=False):
        raise services.InvalidError("the models are already there", "models_path_same")
    if target == location.default:
        target.mkdir(parents=True, exist_ok=True)
    elif not target.is_dir():
        raise services.InvalidError(f"{target} is not a folder here", "models_path_missing")
    try:
        with tempfile.TemporaryFile(dir=target):
            pass
    except OSError as exc:
        raise services.InvalidError(f"{target} is not writable", "models_path_unwritable") from exc
    if same_place(target, current):
        raise services.InvalidError(
            "pick a folder outside the current models folder", "models_path_nested"
        )


def _within(inner: Path, outer: Path) -> bool:
    for p in (inner, *inner.parents):
        if p == outer:
            return True
        with contextlib.suppress(OSError):
            if os.path.samefile(p, outer):
                return True
    return False


def same_place(a: Path, b: Path, nested: bool = True) -> bool:
    """`a` and `b` are one folder or file (or, with `nested`, one holds the other). Links
    are resolved and existing folders compared as files on disk, so another spelling of
    the same place (letter case on a case-insensitive drive, a firmlink) counts too."""
    x, y = Path(os.path.realpath(a)), Path(os.path.realpath(b))
    if not nested:
        return x == y or _same_file(x, y)
    return _within(x, y) or _within(y, x)


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def one_file(a: Path, b: Path) -> bool:
    """`a` and `b` are the same file entry on disk: removing one removes the other. A hard
    link in another folder is a separate entry (its data stays); one in the same folder is
    counted as the same, to be safe."""
    x, y = os.path.realpath(a), os.path.realpath(b)
    return x == y or (_same_file(Path(x), Path(y)) and _same_file(Path(x).parent, Path(y).parent))


def plan(stores: list[MlxDownloads[Any]], target: Path) -> list[Item]:
    items: list[Item] = []
    for store in stores:
        if same_place(target / store.folder, store.root()):
            raise services.InvalidError(
                f"{target / store.folder} leads to the current models folder",
                "models_path_same",
            )
        if linked(target / store.folder):
            raise services.ConflictError(
                f"{target / store.folder} is a link: pick another folder or only switch",
                "models_target_exists",
            )
        for key, entry in store.catalog.items():
            if not store.downloaded(key):
                continue
            dst = target / store.folder / key
            if same_place(dst, store.root() / key):
                raise services.InvalidError(
                    f"{dst} leads to the current copy of {entry.label}", "models_path_same"
                )
            if is_complete(dst, entry):
                items.append(Item(entry, store.root() / key, dst, copy=False))
            elif dst.exists() or dst.is_symlink():
                raise services.ConflictError(
                    f"{dst} already exists: pick another folder or only switch",
                    "models_target_exists",
                )
            else:
                items.append(Item(entry, store.root() / key, dst, copy=True))
    return items


def _names(folder: Path) -> list[str]:
    """The files a download's manifest lists, then the manifest itself."""
    if not (names := owned_files(folder)):
        raise LLMError(f"{folder} is not a complete Argos download")
    return names


def _bytes(items: list[Item]) -> int:
    """What the move copies: the models' own files, not the catalog's estimate."""
    return sum(downloaded_bytes(i.src) for i in items if i.copy)


def downloaded_bytes(folder: Path) -> int:
    """The size of a download's own files; 0 for a folder that is not one (any more)."""
    try:
        return sum((folder / n).stat().st_size for n in _names(folder))
    except (OSError, LLMError):
        return 0


def _copy(src: Path, dst: Path, stop: threading.Event, tick: Callable[[int], None]) -> None:
    with src.open("rb") as reader, dst.open("xb") as writer:  # never over an existing file
        while piece := reader.read(CHUNK):
            if stop.is_set():
                raise LLMError("cancelled")
            writer.write(piece)
            tick(len(piece))
        writer.flush()
        os.fsync(writer.fileno())
    shutil.copystat(src, dst)


def _sha256(path: Path, stop: threading.Event, tick: Callable[[int], None]) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as reader:
        while piece := reader.read(CHUNK):
            if stop.is_set():
                raise LLMError("cancelled")
            digest.update(piece)
            tick(len(piece))
    return digest.hexdigest()


def _stage(item: Item, link: bool, stop: threading.Event, tick: Callable[[int], None]) -> None:
    """The model's files into a hidden folder next to its new place, checked, then renamed."""
    staging = item.dst.with_name(STAGING + item.dst.name)
    make_scratch(staging)
    copied: list[str] = []
    for name in _names(item.src):
        src, dst = item.src / name, staging / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            if not link:
                raise OSError
            os.link(src, dst)  # same volume: instant, no extra space, the old file stays
        except OSError:
            _copy(src, dst, stop, tick)
            copied.append(name)
    if not is_complete(staging, item.entry):
        raise LLMError(f"the copy of {item.entry.label} did not check out")
    manifest: dict[str, Any] = json.loads((staging / MANIFEST).read_text())
    for f in manifest["files"]:
        name, sha = str(f["name"]), f.get("sha256")
        if sha and name in copied and _sha256(staging / name, stop, tick) != sha:
            raise LLMError(f"the copy of {name} does not match its checksum")
    if item.dst.exists() or item.dst.is_symlink():
        raise LLMError(f"{item.dst} appeared during the move")
    (staging / SCRATCH_MARK).unlink()
    staging.rename(item.dst)


def proven_copy(src: Path, dst: Path, stop: threading.Event, tick: Callable[[int], None]) -> None:
    """Raises unless `dst` holds a complete copy of the download in `src` that removing
    `src` cannot touch: the same revision and files, each a different file than its
    original (links resolved: a hard link is fine, a path through a symbolic link to the
    old place is not), at the same size and checksum (the manifest's, else the original's).
    The one check before any original is removed; also catches a drive gone since."""
    names = _names(src)
    old: dict[str, Any] = json.loads((src / MANIFEST).read_text())
    try:
        new: dict[str, Any] = json.loads((dst / MANIFEST).read_text())
    except (OSError, ValueError) as exc:
        raise LLMError(f"{dst} has no readable copy") from exc
    if new.get("revision") != old.get("revision") or owned_files(dst) != names:
        raise LLMError(f"{dst} is not the same download")
    sums = {str(f["name"]): f.get("sha256") for f in old["files"]}
    for name in names:
        a, b = src / name, dst / name
        if one_file(a, b):
            raise LLMError(f"{b} is the original itself")
        if b.stat().st_size != a.stat().st_size:
            raise LLMError(f"{b} is not the size of the original")
        if _sha256(b, stop, tick) != (sums.get(name) or _sha256(a, stop, lambda _n: None)):
            raise LLMError(f"{b} does not match the original")


async def _thread[T](stop: threading.Event, fn: Callable[..., T], *args: Any) -> T:
    """A worker thread that a cancel stops at its next chunk; waited for either way."""
    work = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        stop.set()
        with contextlib.suppress(BaseException):
            await work
        raise


def _same_volume(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_dev == b.stat().st_dev
    except OSError:
        return False


async def _move(
    location: ModelsLocation,
    runtime: MlxLocalRuntime,
    items: list[Item],
    target: Path,
    note: Callable[[str], None],
    progress: Callable[[int, int], None],
) -> None:
    loop = asyncio.get_running_loop()
    stop = threading.Event()
    link = _same_volume(location.path, target)
    copied = await _thread(stop, _bytes, items)
    found = await _thread(stop, _bytes, [replace(i, copy=True) for i in items if not i.copy])
    every = copied + found
    # Copied and read back; copies found there read before the switch; all read again
    # before their originals go.
    total = max(1, 2 * copied + found + every)
    done, sent = 0, 0.0
    progress(0, total)

    def tick(n: int) -> None:  # from the worker thread, at most 4 hops a second
        nonlocal done, sent
        done += n
        if (now := time.monotonic()) - sent >= 0.25:
            sent = now
            loop.call_soon_threadsafe(progress, min(done, total - 1), total)

    async with runtime.lock:  # nothing runs from the old place while it is read
        runtime.unload()
    made: list[Path] = []
    try:
        for item in items:
            if item.copy:
                await _thread(stop, _stage, item, link, stop, tick)
                made.append(item.dst)
            else:  # a copy that was there already: used only if it checks out
                await _thread(stop, proven_copy, item.src, item.dst, stop, tick)
        async with runtime.lock:  # a call during the copy may have loaded an old file
            runtime.unload()
            location.set(target)
    except BaseException:
        for folder in made:  # this move's own copies; the old place is untouched
            with contextlib.suppress(OSError):
                await asyncio.to_thread(remove_owned, folder)
        raise
    finally:
        for item in items:
            with contextlib.suppress(OSError, LLMError):
                await asyncio.to_thread(remove_scratch, item.dst.with_name(STAGING + item.dst.name))
    left: list[str] = []
    for item in items:
        try:
            await _thread(stop, proven_copy, item.src, item.dst, stop, tick)
            await asyncio.to_thread(remove_owned, item.src)
        except (OSError, LLMError, ValueError, KeyError, TypeError):
            left.append(item.entry.label)
    progress(total, total)
    names = ", ".join(left)
    note(
        t(f"완료: 예전 위치에 남은 모델 {names}", f"Done, but still in the old location: {names}")
        if left
        else t("완료: 새 위치로 옮김", "Done: moved to the new location")
    )


def change(
    location: ModelsLocation,
    stores: list[MlxDownloads[Any]],
    runtime: MlxLocalRuntime,
    supervisor: JobSupervisor,
    raw: str | None,
    move: bool,
) -> Job | None:
    """Switches the models folder at once, or starts the move job. Checked and started
    without awaiting anything, so no download or model call can slip in between."""
    if location.busy():
        raise services.ConflictError("the models are being moved", "models_moving")
    if any(store.job(key) is not None for store in stores for key in store.catalog):
        raise services.ConflictError("a model is downloading", "mlx_downloading")
    if runtime.lock.locked():
        raise services.ConflictError("a model is running", "mlx_busy")
    if any(store.lock.locked() for store in stores):  # a delete may be waiting on the database
        raise services.ConflictError("a model is being deleted or put to use", "models_busy")
    target = target_of(location, raw)
    check_target(location, target)
    if move and location.missing():
        raise services.ConflictError(
            f"the models folder {location.path} is not there", "models_location_missing"
        )
    items = plan(stores, target) if move else []
    if not items:
        runtime.unload()  # the runtime lock is free (checked above) and nothing awaits
        location.set(target)
        return None
    if not _same_volume(location.path, target):
        need = _bytes(items)
        if shutil.disk_usage(target).free < need * 1.05:
            raise services.ConflictError("not enough disk space there", "disk_full")
    holder: list[Job] = []
    job = supervisor.start(
        t("모델 옮기기", "Moving models"),
        _move(
            location,
            runtime,
            items,
            target,
            lambda line: supervisor.note(holder[0], line),
            lambda done, total: supervisor.progress(holder[0], done, total),
        ),
        kind="move",
    )
    holder.append(job)
    location.moving = job
    return job
