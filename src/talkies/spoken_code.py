"""Code said aloud: "camel case user id", "dash dash dry run", "slash src slash index dot ts".

For dictation into a terminal or an editor (and the Exact profile); anywhere else these are just
words. Prose has slashes in budgets and camels with heavy cases, so nothing here fires on its
trigger word alone:

- **Cased names** ("camel case ...") take the words after them up to the first of: a pause (any
  punctuation), a small word that starts something else ("in", "and", "the", "is"), a verb
  ("returns", "fails"), another spoken command, or "end case". The small words that names do
  hold are let through where they hold them ("get user *by id*", "created *at*", "*on* click").
  "The camel case ...", "camel case names" and "camel case is ..." are about the style.
- **Flags** ("dash dash ...") end the same way, but a flag that takes a value ends before it
  ("dash dash output json"), and well-known longer ones are listed ("force with lease").
- **Dots, slashes, underscores** join their neighbours only with a reason: a file extension, a
  folder everyone has, an object everyone writes a dot after, a second slash, a dunder.

"Literal" before a trigger leaves it as words, as it does for "comma" (spoken_marks.py).
"""

from __future__ import annotations

import re
from collections.abc import Container

from .spoken_marks import KEEP, release
from .spoken_numbers import SPOKEN_DIGITS, number_at


def _one_of(*words: str) -> frozenset[str]:
    return frozenset(word for group in words for word in group.split())


_CASES = {
    "camel": lambda parts: parts[0].lower() + "".join(map(_capitalised, parts[1:])),
    "pascal": lambda parts: "".join(map(_capitalised, parts)),
    "snake": lambda parts: "_".join(part.lower() for part in parts),
    "kebab": lambda parts: "-".join(part.lower() for part in parts),
    "constant": lambda parts: "_".join(part.upper() for part in parts),
}
_CASE = re.compile(
    r"\b(?P<style>camel|pascal|kebab|kabab|(?:(?:screaming|upper)[ -])?snake|constant)[ -]?case ",
    re.IGNORECASE,
)
_WORD = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?")
_CASE_WORDS = 6  # the longest name taken

# A name ends before these: the small words of a sentence, and the other spoken commands.
_SMALL = _one_of(
    "a an the this that these those and or but nor so if then than else when while where which who"
    " whose what why how because since until unless though although in on at to of for from with"
    " without by into onto over under between through during before after about against as like is"
    " are was were be been being am has have had do does did can could should would will shall may"
    " might must not no i you he she it we they me him her us them my your his our their its"
    " there here please instead everywhere anywhere again also too already anyway throughout"
    " rather both either neither more most very just only"
)
_TRIGGERS = _one_of(
    "dot slash dash hyphen underscore backtick equals comma period colon semicolon dunder"
    " ampersand ellipsis"
)
# Ordinary words that begin a command only before the rest of it: "open brace", "end case".
_TRIGGER_PAIRS = {
    **dict.fromkeys(
        ("open", "close"),
        _one_of("brace bracket curly square angle paren parenthesis quote backtick back"),
    ),
    **dict.fromkeys(("camel", "snake", "kebab", "pascal", "constant", "screaming"), {"case"}),
    **dict.fromkeys(("question", "exclamation"), {"mark", "point"}),
    **dict.fromkeys(("double", "triple"), {"equals", "ampersand"}),
    "end": {"case", "quote"},
    "full": {"stop"},
    "new": {"line", "paragraph"},
}
_VERBS = _one_of(
    "returns fails breaks throws crashes gets takes calls runs needs works contains points goes"
    " uses causes shows looks keeps gives expects accepts renders matches holds stores means makes"
    " wins reads feels helps seems sounds says comes stays becomes changes happens beats fits"
    " applies lives exists look"
)
_TRAILING = _one_of("now here there first next today twice once later")
# After "camel case", these are about the style itself.
_ABOUT_STYLE = _one_of(
    "names naming variables identifiers keys columns methods functions fields properties strings"
    " files folders classes slugs urls routes constants letters words branches tables style"
    " convention conventions format formatting version study studies law lawyer notation"
)
_STYLE_VERBS = _one_of("use uses using prefer prefers like likes want wants avoid hate support")
_BEFORE_STYLE = _one_of(
    "a an the this that these those our my your its their his her some any all in of every each no"
    " proper is are was"
)
_REMARKS = _one_of("across apart per unlike whereas even except right all whenever wherever")
# "A flag called camel case is loading": a name is announced, so "is" may begin it.
_ANNOUNCED = _one_of(
    "called named function method variable const let var def class prop property field column hook"
    " state flag boolean constant type interface rename replace set toggle"
)
_NAME_STARTS = _one_of("is has can should not no in to")
_EVENTS = _one_of(
    "click change submit load error success close open key mouse focus blur scroll drag drop mount"
    " update message press select finish complete start toggle save delete cancel resize input"
)
_BY = _one_of("id name key type index email slug path url date user status")
# "The camel case fetch user function": what the thing is, not part of its name.
_KINDS = _one_of(
    "function method variable column field class component hook constant parameter argument"
    " property endpoint"
)

# Flags that take a value, or are one word: the next word is not theirs.
_ONE_WORD_FLAGS = _one_of(
    "output format model port host name file config message path env environment branch user input"
    " lang language target filter type level project region profile tag registry workspace grep"
    " author since until depth jobs timeout limit count size width height theme reporter coverage"
    " amend watch force help version verbose quiet all global dev prod production json hard soft"
    " mixed cached staged stat oneline graph tags prune rebase squash list delete continue abort"
    " skip fix check build debug release yes resume print exclude include ignore volume network"
    " platform follow tail title body draft label reviewer base head repo interactive detach"
    " patch signoff recursive"
)
_LONGER_FLAGS = _one_of(
    "dry-run save-dev save-exact save-peer force-with-lease force-recreate no-verify no-edit"
    " no-cache no-cache-dir no-ff no-deps no-emit no-commit no-pager no-install no-save no-color"
    " no-tests no-merges no-default-features skip-tests skip-build skip-lib-check skip-permissions"
    " dangerously-skip-permissions log-level max-depth max-retries max-turns max-warnings max-time"
    " max-old-space-size output-dir output-file output-format input-file input-format config-file"
    " base-url build-arg env-file name-only name-status follow-tags allow-empty set-upstream"
    " set-upstream-to print-width run-in-band update-snapshot test-name-pattern ignore-case"
    " ignore-scripts line-number with-deps frozen-lockfile legacy-peer-deps workspace-root"
    " if-present add-dir append-system-prompt permission-mode allowed-tools disallowed-tools"
    " session-id work-tree git-dir first-parent all-features all-targets all-files manifest-path"
    " user-agent data-raw data-binary show-error fail-fast collect-only last-failed failed-first"
    " extra-index-url find-links break-system-packages allow-unrelated-histories fix-only"
    " watch-all"
)
_BEFORE_FLAG = _one_of("with use pass add the run flag option")
_FLAG_ENDS = _SMALL | _one_of("flag flags option options switch argument now first next")
_COMMAND_LINES = _one_of(
    "git npm npx pnpm yarn bun node deno python python3 pip pipx uv pytest ruff cargo go make cmake"
    " docker podman kubectl helm terraform ls cd rm cp mv cat grep rg sed awk tar find chmod chown"
    " curl wget ssh scp rsync brew apt tail head sort wc xargs tmux claude codex gh psql sqlite3"
    " ffmpeg java javac gcc clang swift ruby rails bundle systemctl journalctl kill ps du df mkdir"
    " ip iptables ip6tables"
)
# Ordinary words and names too: "Claude dash I need the tests fixed" has no flag in it.
_WORDY_COMMANDS = _one_of("go make tail head sort find kill cat claude codex java swift ruby")

_EXTENSIONS = _one_of(
    "ts tsx js jsx mjs cjs mts cts d py pyi ipynb rb go rs c h cc cpp hpp cs java kt kts"
    " swift m mm php pl lua ex exs erl hs ml r jl dart scala clj sh bash zsh fish ps1 bat"
    " sql graphql gql proto prisma md mdx rst txt log csv tsv json jsonl json5 yaml yml toml"
    " ini cfg conf lock env xml html htm css scss sass less svg png jpg jpeg gif webp ico"
    " pdf ttf woff woff2 mp3 mp4 wav vue svelte astro tf tfvars gradle plist wasm zip tar gz"
    " whl db sqlite service patch diff example sample map test spec stories config snap bak"
    " tmp orig local"
)
_DOMAINS = _one_of("com org net io dev app ai co")
_DOT_FILES = _one_of(
    "env gitignore gitattributes github gitlab git vscode zshrc bashrc npmrc nvmrc eslintrc"
    " prettierrc dockerignore editorconfig claude cursor husky venv ssh zprofile vimrc tmux"
)
# Names the recogniser writes apart after "dot": "dot git ignore", "dot t s x".
_APART = re.compile(
    r"\bdot (?P<name>git ignore|get ignore|git hub|docker ignore|editor config|vs code|z shrc"
    r"|es lintrc|[a-z] [a-z](?: [a-z]){0,2})\b",
    re.IGNORECASE,
)
_SCHEME_APART = re.compile(
    r"\b(?P<name>h t t p(?: s)?|w s(?: s)?|f t p) (?=colon slash slash\b)", re.I
)
# How Parakeet writes "dot git ignore", now and then.
_GET_IGNORE = re.compile(r"(?<!\w)\.get ?ignore\b", re.IGNORECASE)
_OBJECTS = _one_of(
    "console process self this os math json document window navigator array object app user config"
    " package np pd plt torch module exports react request response req res props state event ctx"
    " context logger sys path re time datetime session client db router params query settings args"
    " options item data result error err node element ref store"
)
# After "this dot" and the like only these: "this dot moved" is a dot.
_MEMBERS = _one_of(
    "log error warn env state props length map filter reduce push pop join split find name id value"
    " key keys values items data config settings current then catch json text parse stringify path"
    " environ exit argv stdout stderr stdin run start stop get set add remove update delete create"
    " save load read write open close send query body params headers status retries model"
)
_FOLDERS = _one_of("src lib dist node_modules usr etc var tmp opt pkg cmd __tests__ __pycache__")
# What a path after "dash dash" begins with, and the git commands that have one there.
_PATHS_BEGIN = _one_of("src lib app apps tests test docs packages components pages")
_GIT_TAKES_PATHS = _one_of("checkout restore diff log add rm reset show blame")
_USUAL_FOLDERS = _FOLDERS | _one_of(
    "app apps tests test docs bin build public components pages api utils hooks scripts packages"
    " assets styles types config home vendor examples migrations controllers models views routes"
    " services store static templates fixtures internal server client web"
)
# "Run slash review", or the command alone at the start.
_BEFORE_AGENT_COMMAND = _one_of("run type use the do try with then") | {""}
# Before a slash these are the sentence's, not a folder: "read slash etc slash hosts".
_BEFORE_PATH = _one_of(
    "open read edit run see check view show update delete remove create add move copy find"
    " cat cd ls visit hit call fix change rename import load use curl get post put patch"
    " ping list under path route file folder directory url endpoint try then now also type"
    " say please"
)
_UNDERSCORERS = _one_of("data people evidence")  # as what a sentence begins with
_BRANCHES = _one_of(
    "origin upstream feature feat fix hotfix bugfix release chore docs refactor wip experiment"
)
_DUNDERS = _one_of(
    "init main name file str repr call enter exit len iter next getitem setitem all dict doc"
    " version new del eq hash post_init"
)
_AGENT_COMMANDS = _one_of(
    "clear compact help init review model cost resume config login logout status memory agents mcp"
    " hooks permissions doctor exit quit context usage plan tasks loop rewind export vim diff undo"
    " new approvals skills plugin fast security-review code-review"
)
_SCHEMES = _one_of(
    "http https ws wss ftp file ssh git redis postgres postgresql mysql mongodb amqp s3 gs"
)

# "All caps" only applies to a bounded identifier, never to the rest of a sentence.
_CAPS_NAME = re.compile(r"\ball caps? (?P<name>[a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b", re.IGNORECASE)
_TRIGGER = re.compile(
    r"\b(?:dot|slash|dash|hyphen|underscore|dunder|back ?tick|colon|equals|pipe|ampersand"
    r"|(?:open|close) (?:brace|curly|bracket|square|angle)|fat arrow|[a-z]+[ -]?case)\b",
    re.IGNORECASE,
)
_LITERAL = re.compile(
    r"\bliteral ((?:(?:dot|slash|dash|hyphen|underscore|dunder|back ?tick|colon|equals|pipe"
    r"|all caps|double[ -]dash|ampersand|(?:open|close) (?:brace|curly|bracket|square|angle)"
    r"|fat arrow"
    r"|(?:camel|pascal|snake|kebab|constant)[ -]?case)(?:[ ]|\b))+)",
    re.IGNORECASE,
)
_ARTICLE = re.compile(
    r"\b(?:a|an|the|this|that|each|every|any|no|one|your|my|our|their|extra|missing|trailing"
    r"|leading|another|single|first|last|word|key|character|symbol) $",
    re.IGNORECASE,
)


def spoken_code(text: str, *, names: Container[str] | None = None) -> str:
    """The text with the code said in it written as code.

    ``names`` are the names the project in front has, letters and digits only and in lowercase
    ("getuserbyid"; see project_terms.py): where the words after "snake case" spell one of them,
    the name ends there, whatever the words.
    """

    return release(write_code(text, names=names))


def write_code(text: str, *, names: Container[str] | None = None) -> str:
    """spoken_code, with signs left around marks that text.py must not close up ("git add .")."""

    text = _emails(text)
    text = _GET_IGNORE.sub(".gitignore", text)
    text = _git_commits(text)
    if not _TRIGGER.search(text) and not _CAPS_NAME.search(text):
        return text
    text = _LITERAL.sub(
        lambda match: re.sub(r"\b(\w)", lambda m: m.group(1) + KEEP, match.group(1)), text
    )
    text = _cased(text, names)
    text = _flags(text)
    text = _joined(text)
    text = _CAPS_NAME.sub(lambda m: m["name"].upper(), text)
    return _symbols(text)


_RANGE = re.compile(
    r"\b(?P<line>git (?:diff|log|rev-list|shortlog) (?:[^.,;:!?\n]*? )??)"
    r"(?P<one>(?!dot\b)[\w/~^-]+)"
    r" dot dot(?P<third> dot)? (?P<two>[\w/~^-]+)(?![\w/~^-]| (?:slash|dash|dot|underscore)\b)",
    re.IGNORECASE,
)
_NO_COMMIT = _SMALL | _TRIGGERS | (_COMMAND_LINES - _WORDY_COMMANDS)
_BACK_FROM_HEAD = re.compile(
    rf"\bhead tilde (?P<back>\d+|{'|'.join(SPOKEN_DIGITS)})\b", re.IGNORECASE
)


def _git_commits(text: str) -> str:
    """ "Git diff main dot dot dot head", "git reset head tilde one"."""

    def back(match: re.Match[str]) -> str:
        if "git" not in _clause_words(text, match.start()):
            return match.group()
        said = match["back"].casefold()
        return f"HEAD~{SPOKEN_DIGITS.get(said, said)}"

    def commits(match: re.Match[str]) -> str:
        one, two = match["one"].casefold(), match["two"].casefold()
        # The folder above: "git diff dash dash stat dot dot slash src", "then cd dot dot and ...".
        flag = one.startswith("-") or re.search(r"(?:\bdash|-) $", match["line"], re.IGNORECASE)
        if flag or one in _NO_COMMIT or two in _NO_COMMIT:
            return match.group()
        return match["line"] + match["one"] + ("..." if match["third"] else "..") + match["two"]

    text = _BACK_FROM_HEAD.sub(back, text)
    return _RANGE.sub(commits, text)


def _capitalised(word: str) -> str:
    return word[:1].upper() + word[1:].lower()


def _clause_words(text: str, start: int) -> list[str]:
    """The words of the clause before ``start``, in lowercase; empty after a pause."""

    before = text[max(0, start - 100) : start]
    if before and not before.endswith(" "):
        return []
    return re.split(r"[.,;:!?…()\n]\s", before)[-1].casefold().split()


def _run(text: str, start: int, most: int) -> list[re.Match[str]]:
    """The words from ``start``, one space (or hyphen) apart, before any punctuation."""

    words: list[re.Match[str]] = []
    while len(words) < most:
        word = _WORD.match(text, start)
        if word is None:
            break
        words.append(word)
        start = word.end()
        if text[start : start + 1] not in (" ", "-"):
            break
        start += 1
    return words


# ---- cased names ---------------------------------------------------------------------------------


def _cased(text: str, names: Container[str] | None) -> str:
    out: list[str] = []
    position = 0
    for match in _CASE.finditer(text):
        if match.start() < position:
            continue
        run = _run(text, match.end(), _CASE_WORDS + 2)
        words = [word.group().casefold() for word in run]
        before = _clause_words(text, match.start())
        style = match["style"].casefold().replace("kabab", "kebab")
        style = "constant" if " " in style or "-" in style else style
        count = _name_length(words, before, names, style)
        if not count:
            continue
        out.append(text[position : match.start()] + _CASES[style]([w.group() for w in run[:count]]))
        position = run[count - 1].end()
        if ended := re.compile(r" end case\b[,.]?", re.IGNORECASE).match(text, position):
            position = ended.end()
    return "".join(out) + text[position:]


def _name_length(
    words: list[str], before: list[str], names: Container[str] | None, style: str
) -> int:
    """How many of the words after "camel case" are the name; 0 when it isn't one."""

    if not words:
        return 0
    if names is not None:
        for count in range(min(len(words), _CASE_WORDS), 1, -1):
            if "".join(words[:count]) in names:
                return count
    previous = before[-1] if before else ""
    told = previous == "is"  # "the variable is snake case user id", or a remark on the style
    if previous in _BEFORE_STYLE and not told:
        return 0
    announced = previous in _ANNOUNCED
    count = 0
    while count < min(len(words), _CASE_WORDS):
        word, following = words[count], words[count + 1] if count + 1 < len(words) else ""
        if "'" in word or "’" in word or _commands(word, following):
            break
        if word in _VERBS and count:
            break
        if word in _SMALL and not _belongs(words, count, following, announced):
            break
        count += 1
    while count > 1 and words[count - 1] in _TRAILING:
        count -= 1
    if count > 2 and words[count - 1] in _KINDS:
        count -= 1
    taken = words[:count]
    if not taken or taken[0] in _VERBS or taken[0].endswith("ly"):
        return 0
    if taken[0] in _ABOUT_STYLE and not (announced and count > 1):
        return 0  # but "a function called camel case format currency"
    if (not before or previous in _STYLE_VERBS) and set(taken[:3]) & _ABOUT_STYLE:
        return 0  # "kebab case file names look better", "we use snake case database columns"
    if style == "constant" and not before and words[count : count + 1] in (["the"], ["a"]):
        return 0  # "constant case loads wear out the staff"
    if told and (count < 2 or taken[0] in _REMARKS or not _ABOUT_STYLE.isdisjoint(taken)):
        return 0  # "the output is snake case json", "the api response is camel case json keys"
    if count == 1 and (taken[0] in _TRAILING or taken[0] in ("me", "everything", "myself")):
        return 0
    return count


def _commands(word: str, following: str) -> bool:
    return word in _TRIGGERS or following in _TRIGGER_PAIRS.get(word, ())


def _belongs(words: list[str], at: int, following: str, announced: bool) -> bool:
    """A small word inside a name: "get user by id", "created at", "on click", "is loading"."""

    word, previous = words[at], words[at - 1] if at else ""
    ends = not following or following in _SMALL or _commands(following, "")
    if at == 0:
        if word == "on":
            return following in _EVENTS
        return announced and word in _NAME_STARTS and not ends
    if word == "by":
        return following in _BY
    if word == "at":
        return ends and previous.endswith(("ed", "expires", "starts", "ends"))
    if word == "in":
        return previous in ("logged", "signed", "checked")
    if word == "on" and at == 1:
        return False
    return word == "not" and following in ("found", "null", "empty", "allowed")


# ---- flags ---------------------------------------------------------------------------------------

_DASHES = re.compile(
    r"\b(?:dash dash|double[ -]dash)(?P<bare>(?: (?:dash dash|double[ -]dash))?) ",
    re.IGNORECASE,
)
_VALUE = re.compile(r" equals (?P<value>[\w./:@-]+)", re.IGNORECASE)
# Flags that take a number: "--max-turns five".
_COUNTING_FLAG = re.compile(
    r"(?<!\S)--(?:max-[a-z-]+|port|depth|jobs|timeout|limit|count|size|width|height|tail|retries)"
    r" (?=[a-z])",
    re.IGNORECASE,
)
_DASH = re.compile(r"\bdash (?P<letters>[A-Za-z]{1,3})(?=$|[ .,;:!?\n])", re.IGNORECASE)
_LETTER_GROUPS = _one_of("la al rf fr xe xzf czf zxf it lah aux nr ri rn pr av avz sl fl")
_BEFORE_COMMAND = _one_of("sudo run pipe then and") | {"", "|"}
# After "dash I" and "dash a" these go on with a sentence.
_SENTENCE_GOES_ON = _one_of(
    "need think want have am agree would will can could should like love use mean know was hope"
    " guess feel see saw forgot said don't didn't can't won't great good nice few lot quick better"
    " bit"
)
# "kill dash 9", "head dash 20", where that is how a command begins.
_DASH_NUMBER = re.compile(
    r"(?P<command>(?:^|[.;|\n] ?|\b(?:sudo|run|pipe|then|and) )(?:kill|head|tail)) dash (?=\d+\b)",
    re.IGNORECASE,
)


def _flags(text: str) -> str:
    out: list[str] = []
    position = 0
    for match in _DASHES.finditer(text):
        if match.start() < position:
            continue
        run = _run(text, match.end(), 9)
        words = [word.group().casefold() for word in run]
        before = _clause_words(text, match.start())
        if _COMMAND_LINES.intersection(before) and _path_after(words, before):
            # "git checkout dash dash src slash index dot ts": the "--" that ends the flags, and
            # then the path, which _joined writes.
            out.append(text[position : match.start()] + "-- ")
            position = match.end()
            continue
        count = _flag_length(words)
        # "period" normally ends a sentence. Require both a command and an explicit
        # value before treating it as the reporting interval in "python … --period 30".
        if (
            len(words) > 1
            and words[0] == "period"
            and (words[1].isdigit() or _VALUE.match(text, run[0].end()))
            and _COMMAND_LINES.intersection(_clause_words(text, match.start()))
        ):
            count = 1
        double = match.group().casefold().startswith("double")
        if double:
            context = set(_clause_words(text, match.start()))
            cues = _BEFORE_FLAG - {"the"} if "-" in match.group() else _BEFORE_FLAG
            if not context & (_COMMAND_LINES | cues):
                count = 0  # "double dash cocktails", "the double-dash punctuation"
        if not count:
            continue
        parts = words[:count]
        # Resolve known names before applying prose stop words. A spoken
        # "force dash with dash lease" must never be shortened to "--force".
        name = [words[0]]
        for i in range(1, len(words)):
            if words[i] in {"dash", "hyphen"}:
                if words[i - 1] in {"dash", "hyphen"}:
                    break  # another flag
                continue
            name.append(words[i])
            if "-".join(name) in _LONGER_FLAGS:
                parts, count = name.copy(), i + 1
        # With explicit separators the name continues even for a value-taking
        # flag, e.g. "double dash log dash level equals info".
        while (
            count + 1 < len(words)
            and words[count] in {"dash", "hyphen"}
            and words[count + 1] not in _TRIGGERS | (_FLAG_ENDS - {"only"})
        ):
            parts.append(words[count + 1])
            count += 2
        flag = "--" + "-".join(parts)
        end = run[count - 1].end()
        if value := _VALUE.match(text, end):
            flag, end = f"{flag}={value['value']}", value.end()
        out.append(text[position : match.start()] + ("-- " if match["bare"] else "") + flag)
        position = end
    text = "".join(out) + text[position:]

    def short(match: re.Match[str]) -> str:
        letters = match["letters"].casefold()
        before = _clause_words(text, match.start())
        known = letters in _LETTER_GROUPS or (letters == "am" and "commit" in before)
        if len(letters) > 1 and not known:
            return match.group()
        after_flag = before[-2:-1] == ["dash"]  # the "a" of "dash a dash m" is no article
        if before and before[-1] in _BEFORE_STYLE | {"em", "en"} and not after_flag:
            return match.group()
        commands = _COMMAND_LINES
        if letters in ("a", "i"):
            if not _flag_alone(text, match.end(), before):
                commands = _COMMAND_LINES - _WORDY_COMMANDS
            following = _WORD.match(text, match.end() + 1)
            goes_on = following.group().casefold().replace("’", "'") if following else ""
            if match["letters"] in ("I", "a") and goes_on in _SENTENCE_GOES_ON:
                return match.group()
        if not set(before) & commands and not (before and before[-1].startswith("-")):
            return match.group()
        return f"-{match['letters']}"

    text = _DASH_NUMBER.sub(r"\g<command> -", _DASH.sub(short, text))
    out, position = [], 0
    for match in _COUNTING_FLAG.finditer(text):
        number = number_at(text, match.end())
        if number is None or number[2]:
            continue
        out.append(text[position : match.end()] + number[0])
        position = number[1]
    return "".join(out) + text[position:]


def _flag_alone(text: str, end: int, before: list[str]) -> bool:
    """Whether "dash a" after "go", "cat" and the like can only be a flag: one of them begins the
    command, and nothing follows, or another flag, a file or a path."""

    begun = {
        word
        for previous, word in zip(["", *before], before, strict=False)
        if previous in _BEFORE_COMMAND
    }
    if begun.isdisjoint(_WORDY_COMMANDS - {"claude", "codex"}):
        return False
    words = [word.group().casefold() for word in _run(text, end + 1, 3)]
    if not words or text[end : end + 1] != " ":
        return not text[end:].strip(" .")
    first, sign, name = (*words, "", "")[:3]
    if first in ("dash", "dot", "slash", "tilde"):
        return True
    written = re.match(r" [\w./~-]*[./~]\w", text[end:])  # "notes.txt", "./cmd"
    return bool(written) or (sign == "dot" and name in _EXTENSIONS) or sign == "slash"


def _path_after(words: list[str], before: list[str]) -> bool:
    """Whether the words after "dash dash" are a file or a folder and not a flag."""

    first, sign, name, after = (*words, "", "", "", "")[:4]
    if first == "dot":
        return sign == "slash" or sign in _DOT_FILES
    if first in _TRIGGERS or first in _SMALL:
        return False
    if sign == "dot":
        # "config dot json", "auth dot service dot ts"; but "outdir dot slash dist" and "env file
        # dot env" are a flag and its value.
        if name in _TRIGGERS or name in _DOT_FILES:
            return False
        return name in _EXTENSIONS or after == "dot"
    if sign != "slash" or not name or name in _TRIGGERS or first in _ONE_WORD_FLAGS:
        return False
    # "prefix slash usr slash local" is a flag and its value, but for git and a usual folder.
    return first in _PATHS_BEGIN or ("git" in before and not _GIT_TAKES_PATHS.isdisjoint(before))


def _flag_length(words: list[str]) -> int:
    for count in range(min(len(words), 5), 1, -1):
        if "-".join(words[:count]) in _LONGER_FLAGS:
            return count
    if not words or words[0] in _SMALL - {"no", "not", "with", "all"} or words[0] in _TRIGGERS:
        return 0
    if words[0] in _ONE_WORD_FLAGS:
        return 1
    count = 1
    while (
        count < min(len(words), 3)
        and words[count] not in _FLAG_ENDS
        and words[count] not in _TRIGGERS
        and not words[count].isdigit()
        and "'" not in words[count]
    ):
        count += 1
    return count


# ---- dots, slashes, underscores ------------------------------------------------------------------

_CONNECTORS = {
    "dot": ".",
    "slash": "/",
    "underscore": "_",
    "dash": "-",
    "hyphen": "-",
    "colon": ":",
}
_PIECE = re.compile(r"[^\s,;:!?()\"“”…]*[^\s,;:!?()\"“”….]")
_NOT_LEFT_OF_DOT = _SMALL | _one_of(
    "red blue green yellow black white orange pink grey gray small big tiny little polka micro"
    " quantum laser connect one another each every use add put place draw see make"
)


class _Piece:
    __slots__ = ("text", "key", "start", "end", "joint")

    def __init__(self, match: re.Match[str]) -> None:
        self.text = match.group()
        self.key = self.text.casefold()
        self.start, self.end = match.span()
        self.joint = _CONNECTORS.get(self.key)


def _joined(text: str) -> str:
    """Join what "dot", "slash" and "underscore" connect, each stretch of them as a whole."""

    if not re.search(r"\b(?:dot|slash|underscore|dunder|hyphen|colon)\b", text, re.IGNORECASE):
        return text

    def together(match: re.Match[str]) -> str:
        name = match["name"].replace(" ", "").casefold()
        name = "gitignore" if name == "getignore" else name
        return f"dot {name}" if name in _EXTENSIONS | _DOMAINS | _DOT_FILES else match.group()

    text = _SCHEME_APART.sub(lambda m: m["name"].replace(" ", "").lower() + " ", text)
    text = _APART.sub(together, text)
    # Keep consecutive spoken digits together only after a connector. The
    # original text survives unless the entire stretch becomes a path.
    pieces: list[_Piece] = []
    for match in _PIECE.finditer(text):
        piece = _Piece(match)
        if (
            len(pieces) >= 2
            and pieces[-2].joint in {"/", "-", "_"}
            and pieces[-1].key in SPOKEN_DIGITS
            and piece.key in SPOKEN_DIGITS
            and text[pieces[-1].end : piece.start] == " "
        ):
            pieces[-1].end = piece.end
        elif (
            len(pieces) >= 2
            and pieces[-2].joint == "/"
            and pieces[-1].key == "v"
            and (piece.key in SPOKEN_DIGITS or piece.key.isdigit())
            and text[pieces[-1].end : piece.start] == " "
        ):
            # "slash api slash v one slash users"
            pieces[-1].key = "v" + SPOKEN_DIGITS.get(piece.key, piece.key)
            pieces[-1].end = piece.end
        else:
            pieces.append(piece)
    for piece in pieces:
        said = text[piece.start : piece.end]
        piece.text = piece.key if said.casefold().startswith("v ") else said

    def tight(index: int) -> bool:
        """Whether nothing but a space parts this piece from the next."""

        return (
            0 <= index < len(pieces) - 1
            and text[pieces[index].end : pieces[index + 1].start] == " "
        )

    out: list[str] = []
    position = 0
    index = 0
    while index < len(pieces):
        piece = pieces[index]
        if piece.key == "dunder" and tight(index) and pieces[index + 1].key in _DUNDERS:
            out.append(text[position : piece.start] + f"__{pieces[index + 1].key}__")
            position = pieces[index + 1].end
            index += 2
            continue
        if piece.joint is None:
            index += 1
            continue
        first = index
        if index and tight(index - 1) and pieces[index - 1].start >= position:
            # "--prefix slash usr slash local": the path is the flag's value, not its name.
            value = piece.joint == "/" and pieces[index - 1].text.startswith("--")
            first = index if value else index - 1
        last = index
        # Words and connectors by turns: "src slash index dot ts"; a word after a word ends it.
        while tight(last) and (pieces[last + 1].joint or pieces[last].joint):
            last += 1
        written = _stretch(pieces[first : last + 1], pieces, first)
        if written is None:
            index = last + 1
            continue
        start, end, code = written
        out.append(text[position : pieces[start].start] + code)
        position = pieces[end - 1].end
        index = max(end, index + 1)
    return "".join(out) + text[position:]


def _stretch(
    pieces: list[_Piece], everything: list[_Piece], offset: int
) -> tuple[int, int, str] | None:
    """(first piece, one past the last, the code) of a stretch worth joining, or None."""

    before = everything[offset - 1].key if offset else ""
    first, last = 0, len(pieces)
    keys = [piece.key for piece in pieces]
    joints = [piece.joint for piece in pieces]
    # "git add dot", "cd dot dot": the folder itself.
    goes_on = keys[-1] in ("and", "then")  # "git add dot and commit"
    dots = len(keys) - 1 - goes_on
    if dots and keys[dots] == "dot" and joints[0] is None:
        line = {piece.key for piece in everything[:offset]} | {keys[0]}
        commands = _COMMAND_LINES - _WORDY_COMMANDS if goes_on else _COMMAND_LINES
        if (
            dots <= 2
            and set(keys[1 : dots + 1]) == {"dot"}
            and keys[0] in {"add", "build", "code", "cd", "ls", "open", "install", "-e", "check"}
            and (line & commands or keys[0] == "cd" or (keys[0] == "code" and not goes_on))
        ):
            return offset + 1, offset + dots + 1, KEEP + "." * dots + KEEP
    # "Run slash code review": a command of two words.
    after = offset + len(pieces)
    if keys[-2:-1] == ["slash"] and len(keys) < 4 and after < len(everything):
        two = everything[after]
        command = f"{keys[-1]}-{two.key}"
        asked = (keys[0] if len(keys) == 3 else before) in _BEFORE_AGENT_COMMAND
        then = everything[after + 1].key if after + 1 < len(everything) else ""
        if (
            command in _AGENT_COMMANDS
            and asked
            and two.start - pieces[-1].end == 1
            and then not in ("time", "times", "cost", "costs", "process", "by")
        ):
            return offset + len(keys) - 2, after + 1, f"/{command}"
    # A small word at the front is the sentence's ("the slash api ...", "to dot env").
    if joints[0] is None and (
        keys[0] in _NOT_LEFT_OF_DOT - {"this"} and not (keys[0] == "this" and joints[1] == ".")
    ):
        first = 1
    while first < last and joints[first] in ("-", ":"):
        first += 1
    # "... slash users endpoint": what follows a word ends it; so does a joint left hanging.
    while last > first and (
        (joints[last - 1] and joints[last - 1] != "_") or keys[last - 1] in _SMALL - {"no"}
    ):
        last -= 1
    keys, joints, taken = keys[first:last], joints[first:last], pieces[first:last]
    if len(keys) < 2 or not any(joints):
        return None
    only = set(joints) == {None, "_"} and joints.count("_") == 1 and len(keys) < len(everything)
    if keys[0] in _UNDERSCORERS and only:
        # "The data underscore growing demand", but "open the data underscore loader", "the data
        # underscore loader dot py" and "data underscore loader" alone.
        at = offset + first
        at -= at > 0 and everything[at - 1].key in _BEFORE_STYLE
        if at == 0 or everything[at].start - everything[at - 1].end > 1:
            return None
    # A word straight after it may be what a last number counts: "docs slash one person".
    after = offset + last
    counted = (
        after < len(everything)
        and everything[after].start - taken[-1].end == 1
        and everything[after].joint is None
        and everything[after].key not in _SMALL | _TRAILING
    )
    code = _write(taken, keys, joints, pieces[first - 1].key if first else before, counted)
    if code is None:
        # The front word may be the sentence's after all: "open dot env", "read slash etc slash".
        if joints[0] is None and len(keys) > 2:
            shorter = _write(taken[1:], keys[1:], joints[1:], keys[0], counted)
            if shorter is not None:
                return offset + first + 1, offset + last, shorter
        return None
    return offset + first, offset + last, code


def _write(
    pieces: list[_Piece], keys: list[str], joints: list[str | None], before: str, counted: bool
) -> str | None:
    """The stretch as code, or None without a reason to join it."""

    parts: list[str] = []
    reasons = 0
    slashes = joints.count("/")
    at = 0
    # An address: "http colon slash slash localhost".
    if keys[0] in _SCHEMES and keys[1:4] == ["colon", "slash", "slash"] and len(keys) > 4:
        rest = "".join(
            joint or _segment(pieces[at], at, keys, joints, counted)
            for at, joint in enumerate(joints[4:], start=4)
        )
        return f"{keys[0]}://{rest}"
    while at < len(keys):
        joint = joints[at]
        following = keys[at + 1] if at + 1 < len(keys) else ""
        previous = keys[at - 1] if at and joints[at - 1] is None else ""
        # The same connector said twice, or more: "dot dot slash", "underscore underscore init".
        run = 1
        while at + run < len(keys) and joints[at + run] == joint:
            run += 1
        if joint is None:
            if run > 1:
                return None
            parts.append(_segment(pieces[at], at, keys, joints, counted))
        elif joint == ".":
            up = run <= 2 and not previous and joints[at + run : at + run + 1] == ["/"]
            joined = bool(reasons)
            if not up and (run > 1 or not _dot_joins(previous, following, slashes, at, joined)):
                return None
            reasons += 1
            parts.append("." * run)
        elif joint == "/":
            if run > 1 or not following or (at == 1 and previous in _BEFORE_PATH):
                return None
            reasons += _slash_joins(previous, following, slashes, before, at, len(keys))
            parts.append("/")
        elif joint == "_":
            if run == 2 and not previous and keys[at + 3 : at + 5] == ["underscore"] * 2:
                parts.append(f"__{pieces[at + 2].text}__")
                reasons += 1
                at += 5
                continue
            # "The results underscore the need", "I can't underscore enough": the verb.
            verb = joints.count("_") == 1 and (
                previous.endswith("s")
                or previous == "cannot"
                or "'" in previous
                or "’" in previous
                or following == "enough"
            )
            if run > 1 or not previous or not following or verb or following in _SMALL:
                return None
            reasons += 1
            parts.append("_")
        elif joint == ":":
            address = previous == "localhost" or "." in "".join(parts)
            if run == 1 and slashes > 1 and joints[at - 1] == "/" and following not in _SMALL:
                parts.append(":")  # "slash users slash colon id"
                at += 1
                continue
            if not previous or not (run == 2 or (following.isdigit() and address)):
                return None
            reasons += 1
            parts.append(":" * run)
        else:
            # A dash joins inside a path or a name that something else already holds together.
            hyphen = keys[at] == "hyphen"
            if run > 1 or not previous or not following or following in _SMALL:
                return None
            if not hyphen and not reasons:
                return None
            reasons += hyphen
            parts.append("-")
        at += run
    named = any(joint is None for joint in joints) or "__" in parts[0]
    return "".join(parts) if reasons and named else None


def _slash_joins(
    previous: str, following: str, slashes: int, before: str, at: int, length: int
) -> bool:
    """Whether this slash is one of a path, so far as its neighbours say."""

    if not previous:
        if at == 0 and length == 2:
            if before.startswith("--") and following in _FOLDERS:
                return True  # "--output slash tmp"
            # One slash and one word: a coding agent's own command ("slash compact").
            return following in _AGENT_COMMANDS and before in _BEFORE_AGENT_COMMAND
        return slashes > 1 and following not in _SMALL
    folders = {previous, following}
    return bool(
        folders & _FOLDERS
        or previous in _BRANCHES
        or folders <= _USUAL_FOLDERS
        or (slashes > 1 and following not in _SMALL)
    )


def _dot_joins(previous: str, following: str, slashes: int, at: int, joined: bool) -> bool:
    if not following or following in _SMALL:
        return False
    if following in _DOT_FILES and previous not in ("process", "meta") and not joined:
        return not previous  # "open dot env": tried again without "open"
    if not previous:
        return joined or (following in _EXTENSIONS and slashes > 0)
    if joined and at > 1:
        return True  # "process dot env dot node"
    if previous in ("star", "asterisk"):
        return following in _EXTENSIONS
    if previous.isdigit() or following.isdigit():
        return previous.isdigit() and following.isdigit()
    if previous == "this":
        return following in _MEMBERS
    if previous in _NOT_LEFT_OF_DOT or following == "product":
        return False
    return following in _EXTENSIONS | _DOMAINS | _MEMBERS or previous in _OBJECTS


def _segment(
    piece: _Piece, at: int, keys: list[str], joints: list[str | None], counted: bool
) -> str:
    if piece.key in ("star", "asterisk"):
        return "*"
    if piece.key == "tilde":
        return "~"
    if (
        at
        and (
            joints[at - 1] in {"/", "-", "_"}
            or (
                joints[at - 1] == "."
                and (keys[at - 2] in SPOKEN_DIGITS or keys[at - 2][-1:].isdigit())
            )
        )
        and piece.key in SPOKEN_DIGITS
        and not (counted and at == len(keys) - 1 and " " not in piece.text)
        and ("/" in joints or ("_" in joints and "." in joints))
    ):
        return "".join(SPOKEN_DIGITS[w] for w in piece.text.casefold().split())
    if joints[max(0, at - 2) : at] == ["/", ":"] and piece.text.isupper():
        return piece.key  # "slash colon ID"
    after_dot = at and joints[at - 1] == "."
    if after_dot and piece.key in _EXTENSIONS | _DOMAINS | _DOT_FILES:
        return piece.key
    # The recogniser's capital on an ordinary folder: "Src slash index".
    if piece.key in _USUAL_FOLDERS and "/" in joints:
        return piece.key
    return piece.text


# ---- email addresses -----------------------------------------------------------------------------

_EMAIL_PART = r"(?:[A-Za-z](?: [A-Za-z]){1,63}(?![A-Za-z0-9])|[A-Za-z0-9]{1,64})"
_EMAIL_LOCAL = rf"{_EMAIL_PART}(?:(?: (?:dot|underscore|dash|hyphen|plus) |[._+-]){_EMAIL_PART})*"
_EMAIL_DOMAIN = rf"{_EMAIL_PART}(?:(?: (?:dot|dash|hyphen) |[.-]){_EMAIL_PART})+"
_EMAIL_AT = re.compile(r" at ", re.I)
_EMAIL_LEFT = re.compile(rf"(?<![\w@./-])(?P<local>{_EMAIL_LOCAL})$", re.I)
_EMAIL_RIGHT = re.compile(rf"(?P<domain>{_EMAIL_DOMAIN})(?![\w@-])", re.I)
_EMAIL_LEAD = re.compile(
    r"\b(?:(?:email|e-mail|mail|contact|copy|cc|bcc)(?: to)?"
    r"|(?:send|email|e-mail|mail|copy|forward) [^.?!\n@]{0,60}\bto"
    r"|(?:email|e-mail|mail|write|write to|reach|contact) (?:me|us|him|her|them) at"
    r"|(?:(?:email|e-mail) )?address(?: is)?|(?:email|e-mail) is|inbox(?: is)?)[ :]+$",
    re.I,
)
# "Send this to people at acme dot com": no mailbox, nor is "my email is hosted at ...".
_NO_MAILBOX = _one_of(
    "people folks everyone everybody someone somebody anyone anybody nobody friends colleagues"
    " customers users clients"
)
_EMAIL_STATE = _one_of(
    "kept set down up live still now here there new old stuck broken found lost gone full empty"
    " wrong right safe secure free busy open public private active inactive idle dead slow fast"
    " late early ready hidden frozen built sent held left sold bought shown given taken written hit"
    " different similar identical correct incorrect unique absent present current temporary"
    " permanent invalid valid normal fine good bad great better worse best worst bouncing offline"
    " online also always never currently only just mostly probably maybe somewhere"
)
# So do words that end as these do, but for names: "blocked", "waiting", "available".
_STATE_ENDING = re.compile(r"(?:ed|ing|able|ible|ful|less|ly)$")
_NAMES_ENDED_SO = _one_of(
    "ted ned fred alfred wilfred manfred winifred jared ahmed mohamed mohammed mohamad syed javed"
    " naveed saeed reed king ming ping ling jing ning xing ying ding sterling fleming irving"
    " billing marketing accounting engineering recruiting hiring booking bookings mailing"
    " lily emily sally molly billy kelly holly polly milly willy carly beverly kimberly ally"
    " elly mable"
)
_EMAIL_TLDS = _DOMAINS | _one_of("edu gov mil int uk us ca au in de fr info biz me tech")
_EMAIL_CONNECTOR = re.compile(r" (dot|underscore|dash|hyphen|plus) ", re.I)
_EMAIL_SYMBOLS = {"dot": ".", "underscore": "_", "dash": "-", "hyphen": "-", "plus": "+"}


def _emails(text: str) -> str:
    """Explicitly spelled addresses, with a cue before a single ordinary name.

    A normal phrase such as "look at example dot com" still goes through path rules.
    Multiword names are not guessed. Spelled letters and separators identify the boundaries.
    """

    if " at " not in text.casefold():
        return text

    out: list[str] = []
    position = 0
    for at in _EMAIL_AT.finditer(text):
        # Bound failed searches too. A valid 64-character local part and 253-character
        # domain fit these windows even when every separator and letter is spoken.
        left = _EMAIL_LEFT.search(text, max(position, at.start() - 768), at.start())
        right = _EMAIL_RIGHT.match(text, at.end(), min(len(text), at.end() + 2048))
        if left is None or right is None:
            continue
        local, domain = left["local"], right["domain"]
        before = text[max(0, left.start() - 80) : left.start()]
        if left.start():
            lead = _EMAIL_LEAD.search(before)
            if lead is None:
                continue
            cue = lead.group().strip().casefold()
            if cue in _one_of("email e-mail mail contact copy address inbox") and _ARTICLE.search(
                before[: lead.start()]
            ):
                continue  # "the mail arrived at ..." is not an address to write
            name = local.casefold()
            state = name in _EMAIL_STATE or (
                _STATE_ENDING.search(name) and name not in _NAMES_ENDED_SO
            )
            if name in _NO_MAILBOX or (cue.endswith(" is") and name.isalpha() and state):
                continue
        if re.fullmatch(r"[A-Za-z0-9]+", local) and (
            not before or local.casefold() in _SMALL | _BEFORE_PATH | _COMMAND_LINES | _VERBS
        ):
            continue

        def component(value: str) -> str:
            value = _EMAIL_CONNECTOR.sub(lambda m: _EMAIL_SYMBOLS[m[1].casefold()], value)
            return value.replace(" ", "").lower()

        local, domain = component(local), component(domain)
        labels = domain.split(".")
        if (
            not 1 <= len(local) <= 64
            or len(domain) > 253
            or labels[-1] not in _EMAIL_TLDS
            or any(
                not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
                for label in labels
            )
            or local.startswith(".")
            or local.endswith(".")
            or ".." in local
        ):
            continue
        out.append(text[position : left.start()] + f"{local}@{domain}")
        position = right.end()
    return "".join(out) + text[position:]


# ---- symbols -------------------------------------------------------------------------------------

_BACKTICKS = re.compile(
    r"\b(?:open |close )?back ?tick\b,? (?P<code>[^\n]{1,80}?),? \b(?:open |close )?back ?tick\b",
    re.IGNORECASE,
)
_SYMBOLS = re.compile(
    r"\b(?:(?P<opening>open (?:curly brace|curly bracket|square bracket|angle bracket|brace|curly"
    r"|bracket)) ?|(?P<closing> ?close (?:curly brace|curly bracket|square bracket|angle bracket"
    r"|brace|curly|bracket))|(?P<operator>double equals|triple equals|fat arrow"
    r"|double ampersand|ampersand ampersand|pipe))\b",
    re.IGNORECASE,
)
_OPERATORS = {
    "double equals": "==",
    "triple equals": "===",
    "fat arrow": "=>",
    "double ampersand": "&&",
    "ampersand ampersand": "&&",
}
_SIGNS = _one_of("sign signs operator operators check comparison symbol")
_CALL = re.compile(
    r"(?P<name>\b(?:[a-z][a-z0-9]*[A-Z]\w*|\w+_\w+|\w+(?:\.\w+)+)) open paren(?:thesis)?\b[ ]?"
    r"(?P<rest>close paren(?:thesis)?\b)?",
)


def _symbols(text: str) -> str:
    text = _BACKTICKS.sub(_backticked, text)

    def symbol(match: re.Match[str]) -> str:
        said = match.group().strip().casefold()
        article = _ARTICLE.search(text[: match.start()])
        if match["operator"]:
            after = re.match(r" ([\w-]+)", text[match.end() :])
            following = after[1].casefold() if after else ""
            if said == "pipe":
                piped = following in _COMMAND_LINES and not article
                return "|" if piped else match.group()
            # "A double equals b" compares; "a double equals sign" is the thing.
            thing = article and (not following or following in _SMALL | _SIGNS)
            return match.group() if thing else _OPERATORS[said]
        if article:
            return match.group()
        shape = "{}" if "brace" in said or "curly" in said else "<>" if "angle" in said else "[]"
        # Only in pairs, so that "open bracket" in a sentence about shelves stays.
        other = "close" if match["opening"] else "open"
        around = text[match.end() :] if match["opening"] else text[: match.start()]
        if not re.search(rf"\b{other} (?:curly|square|angle|brace|bracket)", around, re.I):
            return match.group()
        return shape[0] if match["opening"] else shape[1]

    text = _SYMBOLS.sub(symbol, text)
    text = re.sub(r"(?<=[\w{\[<]) (?=[}\]](?:\W|$))", "", text)

    def call(match: re.Match[str]) -> str:
        if match["name"].rsplit(".", 1)[-1].casefold() in _EXTENSIONS:
            return match.group()
        return match["name"] + ("()" if match["rest"] else "(")

    return _CALL.sub(call, text)


def _backticked(match: re.Match[str]) -> str:
    code = match["code"].strip()
    if _ARTICLE.search(match.string[: match.start()]) or len(code.split()) > 8:
        return match.group()
    if re.search(r"[.!?] |\b(?:and|or|on each)\b", code):
        return match.group()  # two backticks spoken of, not one pair
    return f"`{code}`"
