"""The invented meetings and questions Ask is measured on (run.py), read from a plain text file.

A file has two parts. Meetings, each headed by "## key | when | app | title" ("-" for no title),
then one line per thing said: "m:ss Speaker: words". Then "# questions", one per line:
"kind | question | key@m:ss, key@m:ss": the lines that answer it ("-" for a question no meeting
answers). Kinds: en, hi, hinglish, dev, para (no distinctive word in common with the answer),
cross (asked in another language or script than the meeting's) and none. Nobody in it is real,
and nothing in it was said.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

KINDS = ("en", "hi", "hinglish", "dev", "para", "cross", "none")
LINE = re.compile(r"(\d+):([0-5]\d) ([^:]{1,40}): (\S.*)")


@dataclass
class Meeting:
    key: str
    when: datetime
    app: str
    title: str
    lines: list[tuple[int, str, str]] = field(default_factory=list)  # (seconds, who, words)


@dataclass
class Question:
    kind: str
    text: str
    answers: list[tuple[str, int]]  # (meeting key, seconds)


def load(path: Path) -> tuple[list[Meeting], list[Question]]:
    """The file's meetings and questions; ValueError naming the line that is wrong."""

    meetings: dict[str, Meeting] = {}
    questions: list[Question] = []
    current: Meeting | None = None
    asking = False
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()

        def wrong(why: str, number: int = number) -> ValueError:
            return ValueError(f"{path.name}:{number}: {why}")

        if not line or line.startswith("//"):
            continue
        if line == "# questions":
            asking = True
        elif line.startswith("## ") and not asking:
            parts = [part.strip() for part in line[3:].split("|")]
            if len(parts) != 4 or parts[0] in meetings:
                raise wrong("a meeting is '## key | when | app | title', each key once")
            title = "" if parts[3] == "-" else parts[3]
            current = Meeting(parts[0], datetime.fromisoformat(parts[1]), parts[2], title)
            meetings[current.key] = current
        elif asking:
            parts = [part.strip() for part in line.split(" | ")]
            if len(parts) != 3 or parts[0] not in KINDS:
                raise wrong(f"a question is 'kind | question | answers', kind one of {KINDS}")
            answers = []
            for ref in [] if parts[2] == "-" else parts[2].split(","):
                key, _, at = ref.strip().partition("@")
                minutes, _, seconds = at.partition(":")
                second = int(minutes) * 60 + int(seconds)
                if key not in meetings or second not in {s for s, _, _ in meetings[key].lines}:
                    raise wrong(f"{ref.strip()} is no line above")
                answers.append((key, second))
            if (parts[0] == "none") != (not answers):
                raise wrong("a question of kind none has no answers, and every other has some")
            questions.append(Question(parts[0], parts[1], answers))
        else:
            said = LINE.fullmatch(line)
            if current is None or not said:
                raise wrong("a line is 'm:ss Speaker: words', under a meeting")
            second = int(said[1]) * 60 + int(said[2])
            if current.lines and second <= current.lines[-1][0]:
                raise wrong("a meeting's lines go forward in time")
            current.lines.append((second, said[3].strip(), said[4].strip()))
    return list(meetings.values()), questions


if __name__ == "__main__":
    for name in sys.argv[1:]:
        found, asked = load(Path(name))
        kinds = {kind: sum(q.kind == kind for q in asked) for kind in KINDS}
        lines = [len(meeting.lines) for meeting in found]
        print(f"{name}: {len(found)} meetings, {min(lines)} to {max(lines)} lines, {kinds}")
