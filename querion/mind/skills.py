"""Playbooks: how this company likes a kind of job done, as Markdown files.

They follow the open Agent Skills format (agentskills.io): a folder with a SKILL.md that
starts with a name and a description. The analyst sees only those two for each playbook, and
reads the rest when a job fits. Some come with Querion, others are in `skills/` in its home
folder. A company's own playbook with the same name takes the place of a built-in one.

A playbook steers the analyst for everyone, so a new one is written only after a person who
manages Querion has agreed to it.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from querion.guard.access import Access
from querion.mind import private
from querion.mind.reads import runs
from querion.types import Answer, new_id

if TYPE_CHECKING:
    from querion.config import Config

BUILT_IN = Path(__file__).parent / "playbooks"
FILE = "SKILL.md"
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_MOST_NAME, _MOST_ABOUT, _MOST_BODY = 64, 1024, 20_000
_FENCE = re.compile(r"^```sql(?:[ \t]+(\S+))?[ \t]*\n(.*?)^```", re.MULTILINE | re.DOTALL)


class SkillError(ValueError):
    """The playbook can't be used or saved. The message says why."""


@dataclass
class Skill:
    name: str
    about: str                          # what it does and when to use it
    body: str
    own: bool = True                    # False for those that come with Querion
    by: str = ""
    extra: dict[str, Any] = field(default_factory=dict)         # other fields of the header, kept as they are
    id: str = ""                        # set while it waits for a person's yes

    @property
    def queries(self) -> list[tuple[str, str]]:
        """(source, sql) of the query blocks that name their source."""
        return [(source, sql) for source, sql in _FENCE.findall(self.body) if source]


class Skills:
    def __init__(self, folder: str | Path | None = None, *, built_in: Path | None = BUILT_IN) -> None:
        self.folder = Path(folder) if folder else None
        self.built_in = built_in
        self.problems: list[str] = []
        self.waiting: dict[str, Skill] = {}
        self._kept: dict[Path, tuple[tuple[int, int], Skill | None, str]] = {}

    @classmethod
    def from_config(cls, config: Config) -> Skills:
        return cls(config.home / "skills")

    # Reading ------------------------------------------------------------------------------------

    def all(self) -> list[Skill]:
        """Every playbook by name. Files that a person changed meanwhile are read again."""
        found: dict[str, Skill] = {}
        self.problems = []
        for folder, own in ((self.built_in, False), (self.folder, True)):
            if folder is None or not folder.is_dir():
                continue
            for file in sorted(folder.glob(f"*/{FILE}")):
                skill, fault = self._load(file, own)
                if skill:
                    found[skill.name] = skill
                if fault:
                    self.problems.append(fault)
        return sorted(found.values(), key=lambda s: s.name)

    def get(self, name: str) -> Skill | None:
        return next((s for s in self.all() if s.name == name.strip().lower()), None)

    def _load(self, file: Path, own: bool) -> tuple[Skill | None, str]:
        try:
            stat = file.stat()
            stamp = stat.st_mtime_ns, stat.st_size
            kept = self._kept.get(file)
            if kept is None or kept[0] != stamp:
                try:
                    if stat.st_size > 4 * _MOST_BODY:
                        raise SkillError("it is too long")
                    kept = stamp, parse(file.read_text(encoding="utf-8"), file.parent.name, own=own), ""
                except (SkillError, UnicodeDecodeError) as exc:
                    why = exc if isinstance(exc, SkillError) else "it is not UTF-8 text"
                    kept = stamp, None, f"The playbook {file.parent.name} can't be used: {why}."
                self._kept[file] = kept
            return kept[1], kept[2]
        except OSError as exc:
            return None, f"The playbook {file.parent.name} can't be read: {type(exc).__name__}."

    def prompt(self, limit: int = 3000, *, may: Callable[[Skill], bool] | None = None) -> str:
        """One line for each playbook, for the analyst to choose from."""
        lines, used, left = [], 0, 0
        for skill in self.all():
            if may is not None and not may(skill):
                continue
            line = f"- {skill.name}: {_one(skill.about, 400)}"
            if used + len(line) + 1 > limit - 40:
                left += 1
                continue
            lines.append(line)
            used += len(line) + 1
        return "\n".join([*lines, *([f"({left} more not shown)"] if left else [])])

    # Adding -------------------------------------------------------------------------------------

    def propose(self, name: str, about: str, body: str, *, by: str = "") -> Skill:
        """Hold a new playbook until a person agrees. Nothing is written yet."""
        skill = Skill(slug(name), _one(about, _MOST_ABOUT), _personal_out(private.redact(body)).strip(), True, by, id=new_id("k_"))
        _check(skill)
        self.waiting[skill.id] = skill
        while len(self.waiting) > 50:
            self.waiting.pop(next(iter(self.waiting)))
        return skill

    def accept(self, id: str, *, by: str = "", replace: bool = False) -> Skill:
        """Write a proposed playbook. The caller has checked that this person may manage Querion."""
        skill = self.waiting.get(id)
        if skill is None:
            raise SkillError("That playbook is no longer waiting. Ask for it again.")
        if self.folder is None:
            raise SkillError("There is no folder for playbooks.")
        target = self.folder / skill.name
        if target.exists() and not replace:
            raise SkillError(f"There is already a playbook called {skill.name}. Choose another name, or say that it should be replaced.")
        skill.by = by or skill.by
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        fresh = target / f".{FILE}"
        fresh.write_text(render(skill), encoding="utf-8")
        fresh.replace(target / FILE)
        del self.waiting[id]
        skill.id = ""
        return skill

    def reject(self, id: str) -> bool:
        return self.waiting.pop(id, None) is not None

    def remove(self, name: str) -> bool:
        """Delete one of the company's own playbooks. The built-in ones stay."""
        if self.folder is None or not _NAME.fullmatch(name):
            return False
        target = self.folder / name
        if target.is_symlink() or not (target / FILE).is_file():
            return False
        shutil.rmtree(target)
        return True

    def suggest(self, question: str, answer: Answer) -> Skill | None:
        """After a complex job that went well, a playbook that would do it again. None when the job was simple."""
        queries = list(dict.fromkeys((q.source, q.text.strip()) for q in answer.queries if q.text.strip()))
        if answer.status != "done" or len(queries) < 4:
            return None
        steps = []
        for source, sql in queries[:12]:
            title = next((t.title for t in answer.tables if t.source == source and t.query.strip() == sql and t.title), "")
            steps.append(f"{len(steps) + 1}. {_one(title, 120) or 'Read'}{f' from {source}' if source else ' from the results so far'}:\n\n"
                         f"```sql{f' {source}' if source else ''}\n{sql}\n```")
        asked = _one(_personal_out(question), 200)
        body = (f"# {asked}\n\nThis is how the job was done the first time. Change the dates to the period that is asked for.\n\n"
                "## Steps\n\n"
                + "\n\n".join(steps) + "\n\n## The answer\n\nGive the main figure first, then the reason, then what to look at next.")
        words = [w for w in re.findall(r"[a-z0-9]+", asked.lower()) if w not in _SMALL][:5]
        try:
            about = f'Do the job of "{asked}" again. Use when someone asks for the same for another period.'
            return self.propose("-".join(words) or "job", about, body)
        except SkillError:
            return None


_SMALL = frozenset("""
    a an the of for in on to and or is are was were how what which why did do does me us our we i show give please can you last this
""".split())


def sight(app: Any, access: Access) -> Callable[[Skill], bool]:
    """Whether a role may see a playbook: every query in it has to be one that the role could run."""
    def may(skill: Skill) -> bool:
        return all(runs(app, access, source, sql) for source, sql in skill.queries)
    return may


# The file ------------------------------------------------------------------------------------------

def parse(text: str, folder: str, *, own: bool = True) -> Skill:
    match = re.match(r"\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)(.*)", text, re.DOTALL)
    if not match:
        raise SkillError("it needs a header between two lines of --- with a name and a description")
    try:
        head = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise SkillError("its header isn't valid YAML. Put a description with a colon in quotes") from exc
    if not isinstance(head, dict):
        raise SkillError("its header needs a name and a description")
    metadata = head.get("metadata") if isinstance(head.get("metadata"), dict) else {}
    extra = {k: v for k, v in head.items() if k not in ("name", "description")}
    about = _one(str(head.get("description") or ""), 5000)
    skill = Skill(str(head.get("name") or ""), about, match.group(2).strip(), own, str(metadata.get("by", "")), extra)
    _check(skill)
    if skill.name != folder:
        raise SkillError(f"its name is {skill.name}, and its folder has to be called the same")
    return skill


def render(skill: Skill) -> str:
    head: dict[str, Any] = {"name": skill.name, "description": skill.about, **skill.extra}
    if skill.by:
        head["metadata"] = {**(skill.extra.get("metadata") or {}), "by": skill.by}
    return f"---\n{yaml.safe_dump(head, sort_keys=False, allow_unicode=True, width=1000)}---\n{skill.body}\n"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower())[:_MOST_NAME].strip("-")


def _check(skill: Skill) -> None:
    if not _NAME.fullmatch(skill.name) or len(skill.name) > _MOST_NAME:
        raise SkillError("its name may have small letters a to z, digits and single hyphens, up to 64 characters")
    if not skill.about:
        raise SkillError("it needs a description that says what it does and when to use it")
    if len(skill.about) > _MOST_ABOUT:
        raise SkillError("its description is longer than 1,024 characters")
    if not skill.body:
        raise SkillError("it has no text")
    if len(skill.body) > _MOST_BODY:
        raise SkillError("its text is longer than 20,000 characters")


def _personal_out(text: str) -> str:
    """A query for one customer has that customer in it. A playbook must not."""
    def cover(match: re.Match[str]) -> str:
        return "'[ask for it]'" if private.by_values([match.group(1)]) else match.group(0)
    text = re.sub(r"'((?:[^'\n]|''){3,200})'", cover, text)
    return re.sub(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", "[ask for it]", text)


def _one(text: str, most: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= most else text[:most - 1].rstrip() + "\u2026"
