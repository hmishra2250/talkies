"""``talkies import`` and ``talkies export-dictionary``.

A preview is read here. Importing and undoing go to the service, which holds the dictionary in
memory and would write its own copy back over a change made behind it.
"""

from __future__ import annotations

import argparse
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import published
from . import dictionary_file, move
from .base import ImportProblem


def add_parsers(subparsers: Any) -> None:
    keys = ", ".join(move.APPS)
    parser = subparsers.add_parser(
        "import",
        help="move from another dictation app: its words, replacements and past transcripts",
        description="With no app, list the ones found here (by folder name; nothing is opened). "
        "With one, show what would come over, and change nothing until --apply. Nothing is "
        "written to the other app or sent anywhere.",
    )
    parser.add_argument(
        "app",
        nargs="?",
        help=f"{keys}, or a dictionary file (.csv, .json, .hexwords or one word a line)",
    )
    act = parser.add_mutually_exclusive_group()
    act.add_argument("--apply", action="store_true", help="import it")
    act.add_argument(
        "--undo",
        action="store_true",
        help="take out what was imported from this app (“file”: from dictionary files), except "
        "what you’ve changed or worked on since",
    )
    parser.add_argument(
        "--worked-on",
        action="store_true",
        help="with --undo: also delete the transcripts you’ve since corrected, titled, filed, "
        "added notes to, written up or marked private",
    )
    kinds = ", ".join(move.KINDS)
    parser.add_argument("--only", metavar="KINDS", help=f"just these, with commas: {kinds}")
    off = ", ".join(kind for kind, (_name, _one, on) in move.KINDS.items() if not on)
    parser.add_argument(
        "--also", metavar="KINDS", help=f"these too, which are left out unless asked for: {off}"
    )
    parser.add_argument(
        "--from",
        dest="folder",
        type=Path,
        metavar="FOLDER",
        help="the app’s data folder, when it isn’t where the app keeps it (from an old Mac, say)",
    )
    out = subparsers.add_parser(
        "export-dictionary", help="write your dictionary and snippets as CSV or JSON"
    )
    out.add_argument("output", type=Path, nargs="?", help="a .csv or .json file; default: print")
    out.add_argument(
        "--format", choices=dictionary_file.FORMATS, help="default: the file’s, or csv"
    )


def run(
    args: argparse.Namespace,
    *,
    ask: Callable[[dict[str, Any]], dict[str, Any]],
    load_config: Callable[[], Any],
    open_store: Callable[[], Any],
) -> int:
    try:
        if args.command == "export-dictionary":
            return _export(args, load_config())
        if args.worked_on and not args.undo:
            raise ImportProblem("--worked-on goes with --undo")
        if not args.app:
            if args.apply or args.undo:
                raise ImportProblem("Say which app: talkies import APP")
            return _list()
        key, folder = _which(args)
        if args.undo:
            request = {"action": "undo", "app": key, "worked_on": args.worked_on}
            return _undone(_ask(request, ask, load_config, open_store))
        found = move.preview(key, load_config(), open_store(), folder)
        kinds = _kinds(args, found)
        if not args.apply:
            return _preview(found, kinds, args)
        if not any(shown["new"] for shown in found["kinds"] if shown["key"] in kinds):
            print(f"Nothing new to import from {found['name']}.")
            return 0
        request = {"action": "apply", "app": key, "kinds": kinds}
        if folder is not None:
            request["folder"] = str(folder)
        return _applied(_ask(request, ask, load_config, open_store), args)
    except (ImportProblem, OSError) as exc:
        why = published.problem(exc) if isinstance(exc, OSError) else exc
        print(f"talkies: {why}", file=sys.stderr)
        return 1


def _which(args: argparse.Namespace) -> tuple[str, Path | None]:
    """The app, or "file" and the file named in its place."""

    folder = args.folder.expanduser().resolve() if args.folder else None
    name = str(args.app)
    if name in move.APPS or (args.undo and name == move.FILE.key):
        return name, folder
    path = Path(name).expanduser()
    dictionary = path.suffix.casefold() in (".csv", ".json", ".hexwords")
    if folder is None and not args.undo and (path.is_file() or dictionary):
        return move.FILE.key, path.resolve()
    if args.undo and dictionary:
        raise ImportProblem("Dictionary files are undone together: talkies import file --undo")
    return name, folder


def _kinds(args: argparse.Namespace, found: dict[str, Any]) -> list[str]:
    def listed(value: str | None) -> list[str]:
        names = [name.strip() for name in (value or "").split(",") if name.strip()]
        for name in names:
            if name not in move.KINDS:
                raise ImportProblem(f"No such kind: {name}. There are {', '.join(move.KINDS)}")
        return names

    chosen = listed(args.only) or [s["key"] for s in found["kinds"] if s["on"] and s["new"]]
    return list(dict.fromkeys([*chosen, *listed(args.also)]))


def _ask(
    request: dict[str, Any],
    ask: Callable[[dict[str, Any]], dict[str, Any]],
    load_config: Callable[[], Any],
    open_store: Callable[[], Any],
) -> dict[str, Any]:
    response = ask({"command": "import", **request})
    if response.get("unreachable"):  # it couldn't be started: nothing to be out of step with
        return move.handle(request, load_config(), open_store())
    if not response.get("ok"):
        raise ImportProblem(str(response.get("error") or "Talkies didn’t answer"))
    return response


def _list() -> int:
    apps = move.found()
    here = [app for app in apps if app["found"]]
    for app in here:
        print(f"  {app['key']:<14}{app['name']}{_before(app)}")
    for app in apps:
        if not app["found"] and (app["imported"] or app["worked_on"]):
            print(f"  {app['key']:<14}{app['name']}{_before(app)}")
    if here:
        print("\nSee what one has with `talkies import APP`. Nothing has been opened yet.")
    else:
        names = ", ".join(app.name for app in move.APPS.values())
        print(f"No folder of another dictation app is here. Talkies looks for {names}.")
    return 0


def _before(app: dict[str, Any]) -> str:
    return f"  (imported {str(app['imported']['at'])[:10]})" if app["imported"] else ""


def _preview(found: dict[str, Any], kinds: list[str], args: argparse.Namespace) -> int:
    print(f"{found['name']}\n")
    if not found["kinds"]:
        print("  Nothing here that Talkies can keep")
    for shown in found["kinds"]:
        size = f", {_size(shown['bytes'])}" if shown.get("bytes") else ""
        here = f", {shown['already']:,} already here" if shown["already"] else ""
        also = "modes,apps" if shown["key"] == "apps" and "modes" not in kinds else shown["key"]
        off = "" if shown["key"] in kinds or not shown["new"] else f"  (--also {also})"
        print(f"  {shown['name']:<24}{shown['new']:,} new{here}{size}{off}")
        if shown["new"] and shown.get("note"):
            print(textwrap.fill(shown["note"], 88, initial_indent="    ", subsequent_indent="    "))
        for sample in shown["samples"]:
            print(f"      {sample}")
    if found["left"]:
        print("\nStays behind")
        for line in found["left"]:
            print(f"  {line}")
    if any(shown["new"] for shown in found["kinds"]):
        where = f' --from "{args.folder}"' if args.folder else ""
        print("\nNothing has been changed. Import with")
        print(f"  talkies import {args.app}{where} --apply")
    return 0


def _applied(done: dict[str, Any], args: argparse.Namespace) -> int:
    print(f"Imported from {done['name']}: {_counts(done['added'])}.")
    name = done["app"]
    print(f"Take it out again with `talkies import {name} --undo`.")
    return 0


def _counts(added: dict[str, int]) -> str:
    parts = []
    for kind, (_name, one, _on) in move.KINDS.items():
        if amount := added.get(kind, 0):
            parts.append(f"{amount:,} {one if amount == 1 else one + 's'}")
    return ", ".join(parts) or "nothing"


def _undone(done: dict[str, Any]) -> int:
    history, settings = done["removed"]["history"], done["removed"]["settings"]
    print(
        f"Removed what was imported from {done['name']}: {settings:,} from the dictionary and "
        f"settings, {history:,} from History."
    )
    if done["kept"]:
        print(f"Kept {done['kept']:,} you have changed or use since.")
    if done["worked_on"]:
        print(
            f"Still in History: {_counts(done['worked_on'])} you’ve worked on since. To delete "
            f"what you’ve worked on too: talkies import {done['app']} --undo --worked-on"
        )
    if done["older"]:
        print(f"{done['older']:,} from an earlier `talkies import-{done['app']}` stay in History.")
    return 0


def _size(size: int) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{max(1, round(size / 1e6)):,} MB"


def _export(args: argparse.Namespace, config: Any) -> int:
    kind = args.format
    if not kind:
        json_file = args.output and args.output.suffix.casefold() == ".json"
        kind = "json" if json_file else "csv"
    text = dictionary_file.write(config.replacements, config.snippets, kind)
    if args.output is None:
        print(text, end="")
        return 0
    path = args.output.expanduser()
    try:
        with path.open("x", encoding="utf-8", newline="") as handle:
            handle.write(text)
    except FileExistsError as exc:
        raise ImportProblem(f"{path} is already there: choose another name") from exc
    print(
        f"Wrote {len(config.replacements):,} dictionary entries and {len(config.snippets):,} "
        f"snippets to {path}"
    )
    return 0
