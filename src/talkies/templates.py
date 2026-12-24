"""Write-up templates: the five built in (writeup.TEMPLATES) and the user's own.

The user's templates are a name, the instructions the notes model is given, and optionally the
sections the notes should have, in order. They live in ``templates.json`` in Talkies' config
folder, written 0600 like everything else there, and are read afresh each time one is used, so
the window, ``talkies write-up --template`` and the MCP server always agree on them. Built-in
templates can't be changed or deleted, only duplicated into one of the user's own.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import config_dir, locked_file, write_private_file
from .writeup import DEFAULT_TEMPLATE, GROUNDING, TEMPLATES

MAX_NAME = 60
MAX_INSTRUCTIONS = 4000
MAX_SECTIONS = 15
MAX_SECTION = 80
MAX_TEMPLATES = 50
# Without instructions of their own, a template with sections asks for this.
PLAIN_REQUEST = "Write up notes for this meeting in Markdown."

_lock = threading.Lock()


@dataclass(frozen=True, slots=True)
class Template:
    id: str
    name: str
    instructions: str
    sections: tuple[str, ...] = ()
    builtin: bool = False

    def prompt(self) -> str:
        """What the notes model is asked: the instructions, the sections, and the grounding
        every write-up gets (use only what was said)."""

        request = self.instructions.strip() or PLAIN_REQUEST
        if self.sections:
            headings = "; ".join(f"**{section}**" for section in self.sections)
            request += (
                f" Use these sections, in this order, each as a bold heading: {headings}. "
                "Leave a section out if nothing in the meeting belongs in it."
            )
        return request + GROUNDING

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.name,
            "name": self.name,
            "instructions": self.instructions,
            "sections": list(self.sections),
            "builtin": self.builtin,
        }


@dataclass(slots=True)
class TemplateError(ValueError):
    message: str
    fields: dict[str, str] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message


def templates_path() -> Path:
    return config_dir() / "templates.json"


BUILTIN: tuple[Template, ...] = tuple(
    Template(key, label, text, builtin=True) for key, (label, text) in TEMPLATES.items()
)


def _read(path: Path, *, strict: bool = False) -> list[Template]:
    """The user's templates. A file edited by hand into something unreadable gives none (or
    leaves out what is wrong), rather than no write-ups at all; but before a change
    (``strict``) it is refused, so that saving doesn't write over what couldn't be read."""

    unreadable = TemplateError(
        f"Talkies can't read {path.name}: fix it or move it away, then try again"
    )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        if strict:
            raise unreadable from None
        return []
    items = raw.get("templates") if isinstance(raw, dict) else None
    if strict and not isinstance(items, list):
        raise unreadable
    found: list[Template] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            if strict:
                raise unreadable
            continue
        try:
            found.append(
                _checked(
                    str(item.get("id") or ""),
                    item.get("name"),
                    item.get("instructions"),
                    item.get("sections"),
                    taken=found,
                )
            )
        except TemplateError:
            if strict:
                raise unreadable from None
            continue
    return found


def _write(path: Path, templates: list[Template]) -> None:
    body = {
        "version": 1,
        "templates": [
            {
                "id": t.id,
                "name": t.name,
                "instructions": t.instructions,
                "sections": list(t.sections),
            }
            for t in templates
        ],
    }
    write_private_file(path, json.dumps(body, indent=2, ensure_ascii=True) + "\n")


def custom(path: Path | None = None) -> list[Template]:
    return _read(path or templates_path())


def all_templates(path: Path | None = None) -> list[Template]:
    """Built-in first, then the user's own in the order they were made."""

    return [*BUILTIN, *custom(path)]


def find(key: str, path: Path | None = None) -> Template | None:
    """A template by id, or by name (any case): ``--template "Sales call"`` works too."""

    wanted = (key or "").strip()
    if not wanted:
        return None
    templates = all_templates(path)
    for template in templates:
        if template.id == wanted:
            return template
    folded = wanted.casefold()
    for template in templates:
        if template.name.casefold() == folded:
            return template
    return None


def resolve(key: str | None, path: Path | None = None) -> Template:
    """The template to write up with; an unknown one is refused, naming those there are."""

    template = find(key or DEFAULT_TEMPLATE, path)
    if template is None:
        names = ", ".join(t.id for t in all_templates(path))
        raise ValueError(f"Unknown template: {key}. Templates: {names}")
    return template


def _clean_sections(value: Any) -> tuple[str, ...]:
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, list | tuple):
        raise TemplateError("Sections are a list", {"sections": "Give one section per line"})
    sections: list[str] = []
    for entry in value:
        name = " ".join(str(entry).split()).strip("#*:- ").strip()
        if not name:
            continue
        if len(name) > MAX_SECTION:
            raise TemplateError(
                f"A section name is at most {MAX_SECTION} characters",
                {"sections": f"“{name[:30]}…” is too long"},
            )
        if name.casefold() not in {s.casefold() for s in sections}:
            sections.append(name)
    if len(sections) > MAX_SECTIONS:
        raise TemplateError(
            f"A template has at most {MAX_SECTIONS} sections", {"sections": "Too many sections"}
        )
    return tuple(sections)


def _checked(
    template_id: str,
    name: Any,
    instructions: Any,
    sections: Any,
    *,
    taken: list[Template],
) -> Template:
    clean_name = " ".join(str(name or "").split())
    if not clean_name:
        raise TemplateError("Give the template a name", {"name": "Required"})
    if len(clean_name) > MAX_NAME:
        raise TemplateError(
            f"A name is at most {MAX_NAME} characters", {"name": f"At most {MAX_NAME} characters"}
        )
    clean_sections = _clean_sections(sections)
    text = str(instructions or "").strip()
    if not text and not clean_sections:
        raise TemplateError(
            "Say what the notes should cover, or list their sections",
            {"instructions": "Required unless there are sections"},
        )
    if len(text) > MAX_INSTRUCTIONS:
        raise TemplateError(
            f"Instructions are at most {MAX_INSTRUCTIONS:,} characters",
            {"instructions": f"At most {MAX_INSTRUCTIONS:,} characters"},
        )
    folded = clean_name.casefold()
    for other in (*BUILTIN, *taken):
        if other.id != template_id and other.name.casefold() == folded:
            raise TemplateError(
                f"There is already a template called {other.name}", {"name": "Already used"}
            )
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", template_id) or template_id in TEMPLATES:
        raise TemplateError("Not a template id", {})
    return Template(template_id, clean_name, text, clean_sections)


def _new_id(name: str, taken: list[Template]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:40] or "template"
    used = {t.id for t in (*BUILTIN, *taken)}
    candidate = base if base not in TEMPLATES else f"{base}-1"
    number = 2
    while candidate in used:
        candidate = f"{base}-{number}"
        number += 1
    return candidate


def save(
    *,
    name: Any,
    instructions: Any,
    sections: Any = None,
    template_id: str | None = None,
    restore: bool = False,
    path: Path | None = None,
) -> Template:
    """Add a template (no id) or change one of the user's own (its id). ``restore``: one that was
    deleted, by the id it had."""

    path = path or templates_path()
    with _lock, locked_file(path):
        current = _read(path, strict=True)
        if template_id:
            if template_id in TEMPLATES:
                raise TemplateError("Built-in templates can't be changed. Duplicate it instead")
            index = next((i for i, t in enumerate(current) if t.id == template_id), None)
            known = re.fullmatch(r"[a-z0-9-]{1,60}", template_id)
            if index is None and restore and known and len(current) < MAX_TEMPLATES:
                current.append(_checked(template_id, name, instructions, sections, taken=current))
                index = len(current) - 1
            if index is None:
                raise TemplateError("That template no longer exists")
            others = current[:index] + current[index + 1 :]
            template = _checked(template_id, name, instructions, sections, taken=others)
            current[index] = template
        else:
            if len(current) >= MAX_TEMPLATES:
                raise TemplateError(f"You can keep up to {MAX_TEMPLATES} templates")
            clean_name = " ".join(str(name or "").split())
            template = _checked(
                _new_id(clean_name, current), name, instructions, sections, taken=current
            )
            current.append(template)
        _write(path, current)
    return template


def delete(template_id: str, path: Path | None = None) -> None:
    path = path or templates_path()
    if template_id in TEMPLATES:
        raise TemplateError("Built-in templates can't be deleted")
    with _lock, locked_file(path):
        current = _read(path, strict=True)
        kept = [t for t in current if t.id != template_id]
        if len(kept) == len(current):
            raise TemplateError("That template no longer exists")
        _write(path, kept)


def duplicate(template_id: str, path: Path | None = None) -> Template:
    """A copy of any template, built-in or the user's, as one of the user's own to change."""

    source = find(template_id, path)
    if source is None:
        raise TemplateError("That template no longer exists")
    taken = {t.name.casefold() for t in all_templates(path)}
    number = 1
    while True:
        suffix = " copy" if number == 1 else f" copy {number}"
        # Room kept for the suffix, so a long name's copy is still a different name.
        name = source.name[: MAX_NAME - len(suffix)].rstrip() + suffix
        if name.casefold() not in taken:
            break
        number += 1
    return save(
        name=name,
        instructions=source.instructions,
        sections=list(source.sections),
        path=path,
    )
