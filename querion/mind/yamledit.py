"""Changes one entry in a YAML file and leaves every other character as it was.

People write comments and pick their own order in `meaning.yaml`, and a library that reads
the file and writes it again would lose both. So a change here cuts out exactly the piece of
text it concerns. The parser says where that piece starts and ends, and after every change
the whole text is read again and has to hold what was meant. If it doesn't, only that
section is written afresh.

The file is a mapping of sections, and each section is a list of entries.
"""

from __future__ import annotations

import copy
import re
from typing import Any

import yaml


class YamlError(ValueError):
    """The text isn't usable YAML. The message names the line."""


class _Loader(yaml.SafeLoader):
    """Plain YAML 1.2 values: `on` and `no` are words, 12:30 is not 750, and a date stays as it was written."""


class _Dumper(yaml.SafeDumper):
    """Writes the way people do: a query as a block, a short list on one line."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
        return super().increase_indent(flow, False)

    def ignore_aliases(self, data: Any) -> bool:
        return True


_Loader.yaml_implicit_resolvers = {}
for _tag, _pattern, _first in [
    ("bool", r"true|True|TRUE|false|False|FALSE", "tTfF"),
    ("int", r"[-+]?[0-9]+", "-+0123456789"),
    ("float", r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?", "-+0123456789."),
    ("null", r"~|null|Null|NULL|", ["~", "n", "N", ""]),
]:
    _Loader.add_implicit_resolver(f"tag:yaml.org,2002:{_tag}", re.compile(rf"^(?:{_pattern})$"), list(_first))


def _int(loader: _Loader, node: yaml.ScalarNode) -> int:
    return int(node.value)


_Loader.add_constructor("tag:yaml.org,2002:int", _int)


def _str(dumper: _Dumper, value: str) -> yaml.ScalarNode:
    odd = re.search(r"[ \t]\n|[^\n\t\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", value) or value.startswith((" ", "\n"))
    block = "\n" in value and not odd
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if block else None)


def _list(dumper: _Dumper, value: list[Any]) -> yaml.SequenceNode:
    short = all(isinstance(v, (str, int, float)) and "\n" not in str(v) for v in value) and sum(len(str(v)) + 2 for v in value) < 120
    return dumper.represent_sequence("tag:yaml.org,2002:seq", value, flow_style=short)


_Dumper.add_representer(str, _str)
_Dumper.add_representer(list, _list)


def read(text: str) -> dict[str, Any]:
    try:
        data = yaml.load(text, Loader=_Loader)  # noqa: S506  (a SafeLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"line {mark.line + 1}" if mark else "the file"
        raise YamlError(f"{where}: {getattr(exc, 'problem', None) or 'this is not valid YAML'}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise YamlError("line 1: the file should have sections such as `metrics:` and `terms:`")
    return data


def dump(value: Any, *, width: int = 110) -> str:
    return yaml.dump(value, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=width, default_flow_style=False).removesuffix("...\n")


def append(text: str, section: str, item: dict[str, Any]) -> str:
    want = read(text)
    want[section] = [*(want.get(section) or []), item]
    return _made(text, want, section, lambda: _append(text, section, item))


def update(text: str, section: str, place: int, changes: dict[str, Any]) -> str:
    """Set keys of one entry. A value of None takes the key out."""
    want = copy.deepcopy(read(text))
    entry = want[section][place]
    for name, value in changes.items():
        if value is None:
            entry.pop(name, None)
        else:
            entry[name] = value

    def change() -> str:
        out = text
        for name, value in changes.items():
            out = _set(out, section, place, name, value)
        return out
    return _made(text, want, section, change)


def remove(text: str, section: str, place: int) -> str:
    want = copy.deepcopy(read(text))
    del want[section][place]
    return _made(text, want, section, lambda: _remove(text, section, place))


def _made(text: str, want: dict[str, Any], section: str, change: Any) -> str:
    want = {k: v if v else None for k, v in want.items()}
    for attempt in (change, lambda: _rewrite(text, section, want[section])):
        try:
            out = attempt()
            if {k: v if v else None for k, v in read(out).items()} == want:
                return out
        except (YamlError, LookupError, ValueError):
            continue
    raise YamlError(f"the section `{section}` can't be changed as it is written. Check it for anchors or unusual formatting")


# Finding the place ---------------------------------------------------------------------------------

def _section(text: str, name: str) -> tuple[yaml.Node, yaml.Node] | None:
    root = yaml.compose(text, Loader=_Loader)
    if root is None:
        return None
    return next(((k, v) for k, v in root.value if k.value == name), None)


def _end(text: str, node: yaml.Node) -> int:
    """Where the content of a node really ends. The parser counts comments and empty lines behind it as part of it."""
    if isinstance(node, yaml.CollectionNode) and not node.flow_style and node.value:
        last = node.value[-1]
        return _end(text, last[1] if isinstance(last, tuple) else last)
    start, end = node.start_mark.index, node.end_mark.index
    if isinstance(node, yaml.ScalarNode) and node.style in ("|", ">"):
        # A comment under a block that is indented less isn't part of it, but the parser has already stopped there.
        return start + len(text[start:end].rstrip())
    return end


def _line_start(text: str, place: int) -> int:
    return text.rfind("\n", 0, place) + 1


def _line_end(text: str, place: int) -> int:
    """After the line break of this line."""
    end = text.find("\n", place)
    return len(text) if end < 0 else end + 1


def _shifted(block: str, indent: int) -> str:
    return "".join(" " * indent + line if line.strip() else line for line in block.splitlines(keepends=True))


def _entry(item: dict[str, Any], indent: int) -> str:
    body = dump(item)
    lines = _shifted(body, 2).splitlines(keepends=True)
    lines[0] = "- " + lines[0][2:]
    return _shifted("".join(lines), indent)


def _insert(text: str, place: int, block: str) -> str:
    before = text[:place]
    if before and not before.endswith("\n"):
        before += "\n"
    return before + block + text[place:]


# Changing it ---------------------------------------------------------------------------------------

def _append(text: str, section: str, item: dict[str, Any]) -> str:
    found = _section(text, section)
    if found is None:
        gap = "" if not text.strip() else "\n" if text.endswith("\n") else "\n\n"
        return f"{text}{gap}{section}:\n{_entry(item, 2)}"
    key, value = found
    if isinstance(value, yaml.SequenceNode) and value.value and not value.flow_style:
        place = _line_end(text, _end(text, value))
        block = _entry(item, value.start_mark.column)
        spaced = len(value.value) > 1 and "\n" in block.rstrip("\n") and _spaced(text, value)
        return _insert(text, place, ("\n" if spaced else "") + block)
    if isinstance(value, yaml.SequenceNode) and value.value:
        return _rewrite(text, section, [*read(text)[section], item])
    # `terms:` with nothing after it, or `terms: []`
    if value.end_mark.index > value.start_mark.index:
        text = text[:value.start_mark.index].rstrip(" ") + text[value.end_mark.index:]
    return _insert(text, _line_end(text, key.end_mark.index), _entry(item, 2))


def _spaced(text: str, value: yaml.SequenceNode) -> bool:
    """True when the entries already have an empty line between them."""
    first, second = value.value[0], value.value[1]
    return "\n\n" in text[_end(text, first):second.start_mark.index].replace(" ", "")


def _rewrite(text: str, section: str, items: list[Any] | None) -> str:
    found = _section(text, section)
    body = "".join(_entry(i, 2) for i in items or [])
    if found is None:
        return f"{text.rstrip()}\n\n{section}:\n{body}".lstrip()
    key, value = found
    start = _line_start(text, key.start_mark.index)
    return text[:start] + f"{section}:\n{body}" + text[_line_end(text, max(key.end_mark.index, _end(text, value))):]


def _pair(text: str, section: str, place: int, name: str) -> tuple[yaml.MappingNode, tuple[yaml.Node, yaml.Node] | None]:
    found = _section(text, section)
    if found is None:
        raise LookupError(section)
    entry = found[1].value[place]
    return entry, next(((k, v) for k, v in entry.value if k.value == name), None)


def _set(text: str, section: str, place: int, name: str, value: Any) -> str:
    entry, pair = _pair(text, section, place, name)
    if entry.flow_style:
        data = read(text)[section][place]
        if value is None:
            data.pop(name, None)
        else:
            data[name] = value
        flat = yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=10_000, default_flow_style=True).strip()
        return text[:entry.start_mark.index] + flat + text[entry.end_mark.index:]
    indent = entry.start_mark.column
    if pair is None:
        if value is None:
            return text
        return _insert(text, _line_end(text, _end(text, entry)), _shifted(dump({name: value}), indent))
    key, old = pair
    if value is None:
        if key is entry.value[0][0]:
            raise LookupError(name)
        return text[:_line_start(text, key.start_mark.index)] + text[_line_end(text, _end(text, old)):]
    fresh = _shifted(dump({name: value}), indent).lstrip().rstrip("\n")
    fresh = fresh[fresh.index(":") + 1:].lstrip(" ")
    inline = isinstance(old, yaml.ScalarNode) or old.flow_style
    start = old.start_mark.index if inline and old.end_mark.index > old.start_mark.index else key.end_mark.index + 1
    end = _end(text, old)
    gap = "" if start == old.start_mark.index else "" if fresh.startswith("\n") else " "
    return text[:start] + gap + fresh + text[max(end, start):]


def _remove(text: str, section: str, place: int) -> str:
    found = _section(text, section)
    if found is None:
        raise LookupError(section)
    value = found[1]
    if value.flow_style:
        items = read(text)[section]
        del items[place]
        return _rewrite(text, section, items)
    entry = value.value[place]
    start, end = _line_start(text, entry.start_mark.index), _line_end(text, _end(text, entry))
    if place + 1 < len(value.value):                     # one of the two empty lines goes with it
        after = text[end:]
        gap = len(after) - len(after.lstrip("\n"))
        before = text[:start]
        if gap and (before.endswith("\n\n") or place == 0):
            end += gap
    return text[:start] + text[end:]
