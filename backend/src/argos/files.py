"""Writing files inside Argos's data and models folders: a new file is created exclusively
and never through a link (O_EXCL | O_NOFOLLOW: a file or link of that name, even one that
appears meanwhile, fails the write instead of having its target overwritten), and a
file that already exists is replaced atomically from such a new file."""

import contextlib
import os
import uuid
from pathlib import Path

NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW


def write_new(path: Path, data: bytes) -> None:
    """Writes `data` to `path`, which must not exist yet (nor be a link)."""
    fd = os.open(path, NEW, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise


def replace_with(path: Path, data: bytes) -> None:
    """Writes `data` to a new hidden file next to `path`, then renames it over `path`
    (a rename replaces a link itself, never its target)."""
    part = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
    write_new(part, data)
    try:
        part.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            part.unlink()
        raise
