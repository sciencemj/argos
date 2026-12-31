"""Daily database backups: SQLite's online backup API (a consistent copy while Argos
writes) into data_dir/backups, owner-only (0700 folder, 0600 files, whatever the umask;
the folder is refused if it is a link), newest `keep` kept. A timer job checks every hour
and backs up when the newest copy is older than `backup_interval_hours`; "지금 백업"
in Settings backs up right away. A copy is written under a hidden temporary name
(`.tmp-argos-…`, created owner-only inside the folder opened without following links)
and renamed to its final name only once SQLite has finished and closed it, so a listed
backup is always complete. Restoring is by hand (quit Argos, copy a backup over the
database file)."""

import asyncio
import contextlib
import os
import re
import sqlite3
import stat
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import services
from argos.config import Settings
from argos.i18n import t
from argos.models import utcnow
from argos.supervisor import JobSupervisor

SETTING = "backup"  # app_setting: {"keep": n}
NAME = re.compile(r"argos-os-(\d{8}-\d{6})\.db")
TMP_PREFIX = ".tmp-argos-"
CHECK_EVERY = 3600.0
FIRST_CHECK = 120.0


@dataclass
class BackupFile:
    name: str
    size: int
    created_at: datetime


def _folder(directory: Path) -> None:
    """data_dir/backups as a real, private folder (never through a link)."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = os.lstat(directory)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise services.ForbiddenError("the backup folder is not a plain folder", "backup_folder")
    if info.st_uid != os.getuid():
        raise services.ForbiddenError("the backup folder belongs to another user", "backup_folder")
    os.chmod(directory, 0o700, follow_symlinks=False)


def _open_folder(directory: Path) -> int:
    """The backup folder itself, never through a link (OSError otherwise)."""
    return os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def _listed(folder: int) -> list[BackupFile]:
    """Backups in an open folder, oldest first: plain files only, read through the
    descriptor (a folder swapped for a link meanwhile is never followed)."""
    found: list[BackupFile] = []
    for name in os.listdir(folder):
        match = NAME.fullmatch(name)  # hidden temporary copies never match
        if match is None:
            continue
        try:
            info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        moment = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
        found.append(BackupFile(name, info.st_size, moment))
    return sorted(found, key=lambda b: b.name)


def list_backups(directory: Path) -> list[BackupFile]:
    """Oldest first; nothing when the folder is missing or is a link."""
    try:
        folder = _open_folder(directory)
    except OSError:
        return []
    try:
        return _listed(folder)
    finally:
        os.close(folder)


def backup_db(db_file: Path, directory: Path, keep: int, now: datetime) -> BackupFile:
    _folder(directory)
    name = f"argos-os-{now.astimezone(UTC):%Y%m%d-%H%M%S}.db"
    folder = _open_folder(directory)
    try:
        info = os.fstat(folder)
        if info.st_uid != os.getuid():
            raise services.ForbiddenError(
                "the backup folder belongs to another user", "backup_folder"
            )
        # A copy left by a crash is never a backup: clear it (journals too).
        for entry in os.listdir(folder):
            if entry.startswith(TMP_PREFIX):
                with contextlib.suppress(OSError):
                    os.unlink(entry, dir_fd=folder)
        try:
            os.stat(name, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(name)
        temp = f"{TMP_PREFIX}{uuid.uuid4().hex}.db"
        # Created owner-only before SQLite opens it (sqlite would use the umask).
        fd = os.open(
            temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=folder
        )
        try:
            os.fchmod(fd, 0o600)
            made = os.fstat(fd)
            try:
                # SQLite never opens a path in the backup folder: the consistent copy
                # is made in memory and its bytes go to the descriptor opened above.
                # shortcut: the whole database is held in memory once; stream pages if
                # databases grow past a few hundred MB.
                source = sqlite3.connect(db_file)
                try:
                    copy = sqlite3.connect(":memory:")
                    try:
                        source.backup(copy)
                        data = copy.serialize()
                    finally:
                        copy.close()
                finally:
                    source.close()
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view) :]
                # The name still points at the file written (not one swapped in meanwhile).
                now_there = os.stat(temp, dir_fd=folder, follow_symlinks=False)
                if (now_there.st_dev, now_there.st_ino) != (made.st_dev, made.st_ino):
                    raise services.ForbiddenError("the backup file was replaced", "backup_folder")
                os.fsync(fd)
                os.rename(temp, name, src_dir_fd=folder, dst_dir_fd=folder)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(temp, dir_fd=folder)
                raise
        finally:
            os.close(fd)
        size = os.stat(name, dir_fd=folder, follow_symlinks=False).st_size
        # Retention in the same folder, through the same descriptor.
        for old in _listed(folder)[: -max(1, keep)]:
            with contextlib.suppress(OSError):
                os.unlink(old.name, dir_fd=folder)
    finally:
        os.close(folder)
    return BackupFile(name, size, now)


class Backups:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        supervisor: JobSupervisor,
        settings: Settings,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.supervisor = supervisor
        self.settings = settings
        self.directory = settings.data_dir / "backups"
        self._lock = asyncio.Lock()
        self.last_error: str | None = None

    async def keep(self) -> int:
        async with self.sessionmaker() as session:
            saved: dict[str, int] = await services.get_setting(session, SETTING) or {}
        return int(saved.get("keep") or self.settings.backup_keep)

    def list(self) -> list[BackupFile]:
        return list_backups(self.directory)[::-1]

    async def run(self) -> BackupFile:
        async with self._lock:
            keep = await self.keep()
            try:
                made = await asyncio.to_thread(
                    backup_db, self.settings.db_file, self.directory, keep, utcnow()
                )
            except (OSError, sqlite3.Error) as exc:
                self.last_error = f"{type(exc).__name__}"
                raise services.KernelError("backup failed", "backup_failed") from exc
            self.last_error = None
            return made

    def due(self, now: datetime) -> bool:
        found = list_backups(self.directory)
        interval = timedelta(hours=self.settings.backup_interval_hours)
        return not found or found[-1].created_at + interval <= now

    async def loop(self) -> None:
        await asyncio.sleep(FIRST_CHECK)  # not in the busy first minutes after a start
        while True:
            if self.settings.backup_interval_hours > 0 and self.due(utcnow()):
                job = self.supervisor.start(
                    t("DB 백업", "Database backup"), self.run(), kind="backup"
                )
                with contextlib.suppress(Exception):
                    await asyncio.shield(job.task)
            await asyncio.sleep(CHECK_EVERY)
