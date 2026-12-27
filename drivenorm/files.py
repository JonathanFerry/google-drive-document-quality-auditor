"""Writing files so that a crash leaves the old file or the new one, never half of one."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class InRepository(Exception):
    """What was read from a Drive must not end up in a commit."""


def outside_repositories(path: Path) -> None:
    """Refuse a place inside a git repository. A home folder that is one does not count:
    some people keep their settings that way, and everything they have is in it."""
    place, parent = path.resolve(), path.parent.resolve()  # a link is replaced, not followed
    for folder in (place, *place.parents, parent, *parent.parents):
        if (folder / ".git").exists() and folder != Path.home().resolve():
            raise InRepository(
                f"{path} is inside the git repository {folder}, where private data could be "
                "committed by mistake. Choose a place outside it. For drivenorm's own folder, "
                "set DRIVENORM_HOME"
            )


def private_folder(path: Path) -> None:
    """Make a folder that only its owner can open. Existing folders keep their settings."""
    outside_repositories(path)
    if not path.exists():
        private_folder(path.parent)
        path.mkdir(mode=0o700, exist_ok=True)


def write_private(path: Path, text: str) -> None:
    """Replace ``path`` in one step. The new file is private from the moment it exists."""
    private_folder(path.parent)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
