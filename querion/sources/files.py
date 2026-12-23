"""A folder, or a list, of CSV, TSV, Excel, JSON and Parquet files that answer SQL as tables.

    - name: exports
      kind: files
      path: data/exports            # a folder, one file, or a pattern such as data/*.csv
      tables:                       # optional: several files as one table
        orders: orders_*.csv

Only files inside that folder are read, also when a link in it points elsewhere.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from querion.sources._apart import Job, Limits, read_apart, take
from querion.sources._duck import table_name
from querion.sources._errors import fault
from querion.sources._reading import READABLE
from querion.sources._snapshot import Loader, Snapshot
from querion.sources.base import SourceError

MOST_FILES = 500
LIMITS = Limits(seconds=600, disk=10_000_000_000)        # these are the owner's own files, which may be large


@dataclass(frozen=True)
class Item:
    """One table to be, and the files it comes from."""

    name: str
    paths: tuple[Path, ...]
    about: str
    stamp: tuple[tuple[str, int, int], ...]


class Files(Snapshot):
    kind = "files"
    proof = "Tested against real CSV, Excel, JSON and Parquet files"

    def __init__(self, name: str, settings: dict[str, Any]) -> None:
        super().__init__(name, settings)
        self._made: dict[Item, list[str]] = {}
        self._broken: dict[str, str] = {}

    async def _changed(self) -> bool:
        return set(await asyncio.to_thread(self._items)) != set(self._made)

    async def _fill(self, loader: Loader) -> None:
        items = await asyncio.to_thread(self._items)
        same = [i for i in items if loader.before and self._made.get(i)]
        fresh = [i for i in items if i not in set(same)]
        read = await read_apart([Job(i.paths, i.name, i.about) for i in fresh], self.folder, LIMITS)

        def work() -> tuple[dict[Item, list[str]], dict[str, str]]:
            made = {item: self._made[item] for item in same}
            for table in (t for tables in made.values() for t in tables):
                loader.keep(table)
            broken: dict[str, str] = {}
            for item, one in zip(fresh, read):                              # one bad file shouldn't hide the others
                made[item] = [t.name for t in one.tables]
                if one.fault:
                    broken[item.about] = one.fault
                else:
                    take(loader.db, one)
                one.clear()
            return made, broken
        made, broken = await asyncio.to_thread(work)
        if not any(made.values()):
            raise SourceError(next(iter(broken.values()), "There are no files to read."))
        self._made, self._broken = made, broken

    async def _facts(self) -> tuple[str, bool | None, str]:
        await self._refresh()
        files = sum(len(i.paths) for i, tables in self._made.items() if tables)
        tables = sum(len(t) for t in self._made.values())
        text = f"{tables} {'table' if tables == 1 else 'tables'} from {files} {'file' if files == 1 else 'files'}. The files are only read."
        if self._broken:
            text += " Not read: " + " ".join(list(self._broken.values())[:3])
        return text, False, ""

    def _items(self) -> list[Item]:
        base = Path(self.settings.get("base_dir") or ".").resolve()
        given = self.settings.get("paths") or self.settings.get("path") or self.settings.get("folder")
        if not given:
            raise SourceError("Set 'path' to a folder or a file.")
        found: dict[Path, Path] = {}                                        # file -> the folder it may be read from
        for one in given if isinstance(given, list) else [given]:
            for path, root in _files(base, str(one)):
                found.setdefault(path, root)
        if not found:
            raise SourceError(f"There are no CSV, Excel, JSON or Parquet files in {_first(given)}.")
        if len(found) > MOST_FILES:
            raise SourceError(f"{_first(given)} holds more than {MOST_FILES} files. Choose fewer with a pattern such as orders_*.csv.")
        items, taken = [], set()
        for name, rule in (self.settings.get("tables") or {}).items():
            group = tuple(p for p, root in found.items() if p.match(str(rule)))
            if not group:
                raise SourceError(f"No file fits '{rule}', which should make the table {name}.")
            items.append(Item(table_name(str(name)), group, f"{len(group)} files: {rule}", _stamp(group)))
            taken.update(group)
        names = {i.name for i in items}
        for path, root in found.items():
            if path in taken:
                continue
            inside = path.relative_to(root)
            choices = [path.stem, "_".join([*inside.parts[:-1], path.stem]), "_".join([*inside.parts[:-1], path.stem, path.suffix[1:]])]
            name = next((n for n in map(table_name, choices) if n not in names), "")
            count = 1
            while not name or name in names:
                count += 1
                name = f"{table_name(choices[-1])}_{count}"
            names.add(name)
            items.append(Item(name, (path,), f"From {inside}", _stamp((path,))))
        return items


def _files(base: Path, given: str) -> list[tuple[Path, Path]]:
    """Files with the folder that bounds them. A link that leads out of the folder is left out."""
    if re.match(r"\w{2,}://", given):
        raise SourceError("Files are read from this computer only, not from a web address.")
    full = base / Path(given).expanduser()
    if any(c in given for c in "*?["):
        root = next(p for p in full.parents if not any(c in str(p) for c in "*?[")).resolve()
        pattern = str(full.relative_to(next(p for p in full.parents if not any(c in str(p) for c in "*?["))))
        paths = root.glob(pattern) if root.is_dir() else []
    elif full.is_dir():
        root = full.resolve()
        paths = root.rglob("*")
    elif full.is_file():
        return [(full.resolve(), full.resolve().parent)]
    else:
        raise fault(f"There is no file or folder '{full.name}' where 'path' points.", f"It points to {full}.")
    out = []
    for path in sorted(paths):
        inside = path.relative_to(root)
        if path.suffix.lower() not in READABLE or any(p.startswith((".", "~$")) for p in inside.parts) or not path.is_file():
            continue
        if path.resolve().is_relative_to(root):
            out.append((path, root))
    return out


def _stamp(paths: tuple[Path, ...]) -> tuple[tuple[str, int, int], ...]:
    out = []
    for path in paths:
        facts = path.stat()
        out.append((str(path), facts.st_mtime_ns, facts.st_size))
    return tuple(out)


def _first(given: Any) -> str:
    return str(given[0] if isinstance(given, list) else given)
