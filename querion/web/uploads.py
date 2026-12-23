"""Files a person adds to a question: only tables, only so big, and really what they claim to be."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

from querion.sources.base import SourceError
from querion.types import new_id
from querion.web.hall import safe_name

LIMIT = 25 * 1024 * 1024            # one file
EACH_PERSON = 500 * 1024 * 1024
AT_ONCE = 5                         # files with one question
KINDS = {
    ".csv": "text/csv", ".tsv": "text/tab-separated-values",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class UploadError(RuntimeError):
    def __init__(self, words: str, status: int = 400) -> None:
        super().__init__(words)
        self.status = status


async def take(folder: Path, name: str, body: AsyncIterator[bytes], room: int) -> tuple[str, Path, str]:
    """Writes the file and gives its name, place and type. Nothing stays behind when it is refused."""
    name = safe_name(name)
    end = Path(name).suffix.lower()
    if end not in KINDS:
        raise UploadError("Querion reads CSV, TSV and Excel (.xlsx) files.", 415)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)      # noqa: ASYNC240  # a moment on the local disk
    path = folder / f"{new_id()}{end}"
    size = 0
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            async for part in body:
                size += len(part)
                if size > LIMIT:
                    raise UploadError(f"{name} is larger than {LIMIT // 1024 // 1024} MB.", 413)
                if size > room:
                    raise UploadError("Your files take too much room. Delete older conversations with files first.", 413)
                out.write(part)
        if not size:
            raise UploadError(f"{name} is empty.")
        _check(path, name, end)
    except BaseException:
        path.unlink(missing_ok=True)
        folder.rmdir()                                          # noqa: ASYNC240
        raise
    return name, path, KINDS[end]


def _check(path: Path, name: str, end: str) -> None:
    if end == ".xlsx":
        from querion.workbench import check_file
        try:
            check_file(path, name)                              # the same limits as when it is read
        except SourceError as exc:
            raise UploadError(str(exc), 415) from exc
        return
    with path.open("rb") as file:
        start = file.read(65536)
    if b"\x00" in start and not start.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise UploadError(f"{name} isn't a text table.", 415)
