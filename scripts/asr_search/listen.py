"""Private, blinded listening comparisons. Uses only Python's standard library."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ENGINES = ("stock", "corrected", "nano")
PAIRS = (("stock", "corrected"), ("stock", "nano"), ("corrected", "nano"))
ID = re.compile(r"[a-f0-9]{24}\Z")
SHA = re.compile(r"[a-f0-9]{64}\Z")
MAX_BODY = 128 * 1024


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def atomic_json(path, value):
    descriptor, name = tempfile.mkstemp(prefix=".listening-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        temporary.unlink(missing_ok=True)


class Study:
    def __init__(self, folder):
        self.folder = Path(folder).absolute()
        if self.folder.is_symlink() or not self.folder.is_dir():
            raise ValueError("Study must be a real directory")
        os.chmod(self.folder, 0o700)
        self.folder = self.folder.resolve()
        panel = self.folder / "panel.jsonl"
        audio = self.folder / "audio"
        if panel.is_symlink() or audio.is_symlink() or not audio.is_dir():
            raise ValueError("Panel and audio must be local regular files")
        os.chmod(panel, 0o600)
        os.chmod(audio, 0o700)
        self.rows = {}
        for line in panel.read_text().splitlines():
            row = json.loads(line)
            key = row.get("id", "")
            if (
                not isinstance(key, str)
                or not ID.fullmatch(key)
                or key in self.rows
                or not isinstance(row.get("sha256"), str)
                or not SHA.fullmatch(row["sha256"])
                or any(not isinstance(row.get(engine), str) for engine in ENGINES)
            ):
                raise ValueError("Invalid or duplicate panel row")
            wav = audio / (key + ".wav")
            if wav.is_symlink() or not wav.is_file() or digest(wav) != row["sha256"]:
                raise ValueError("Audio missing or fingerprint changed")
            os.chmod(wav, 0o600)
            self.rows[key] = row
        if not self.rows:
            raise ValueError("Empty panel")
        self.lock = threading.Lock()
        self.path = self.folder / "listening.json"
        if self.path.is_symlink():
            raise ValueError("Invalid state path")
        fingerprint = digest(panel)
        if self.path.exists():
            os.chmod(self.path, 0o600)
            self.state = json.loads(self.path.read_text())
            if self.state.get("panel_sha256") != fingerprint:
                raise ValueError("Panel changed after listening began")
            self._validate_state()
        else:
            layout = {}
            order = []
            for priority in range(3):
                group = [key for key, row in self.rows.items() if self.priority(row) == priority]
                secrets.SystemRandom().shuffle(group)
                order.extend(group)
            for key, row in self.rows.items():
                groups = {}
                for engine in ENGINES:
                    groups.setdefault(row[engine], []).append(engine)
                options = list(groups.values())
                secrets.SystemRandom().shuffle(options)
                layout[key] = options
            self.state = {
                "version": 1,
                "panel_sha256": fingerprint,
                "token": secrets.token_hex(32),
                "order": order,
                "layout": layout,
                "reviews": {},
            }
            atomic_json(self.path, self.state)

    @staticmethod
    def priority(row):
        if re.findall(r"[\w']+", row["stock"].casefold()) != re.findall(
            r"[\w']+", row["corrected"].casefold()
        ):
            return 0
        return 1 if len({row[engine] for engine in ENGINES}) > 1 else 2

    def _validate_state(self):
        state = self.state
        if (
            state.get("version") != 1
            or not isinstance(state.get("token"), str)
            or not SHA.fullmatch(state["token"])
            or len(state["order"]) != len(self.rows)
            or set(state["order"]) != set(self.rows)
            or set(state["layout"]) != set(self.rows)
            or not isinstance(state.get("reviews"), dict)
        ):
            raise ValueError("Invalid listening state")
        for key, options in state["layout"].items():
            if (
                not options
                or any(not group for group in options)
                or sorted(engine for group in options for engine in group) != sorted(ENGINES)
                or any(len({self.rows[key][engine] for engine in group}) != 1 for group in options)
                or len({self.rows[key][group[0]] for group in options}) != len(options)
            ):
                raise ValueError("Invalid blinded layout")
        for key, review in state["reviews"].items():
            self.validate_review(key, review)

    def validate_review(self, key, value):
        if key not in self.rows or not isinstance(value, dict):
            raise ValueError("Unknown clip")
        selected = value.get("selected", [])
        options = self.state["layout"][key]
        allowed = [chr(97 + index) for index in range(len(options))]
        if (
            not isinstance(selected, list)
            or any(not isinstance(option, str) or option not in allowed for option in selected)
            or len(selected) != len(set(selected))
            or any(
                type(value.get(field, False)) is not bool
                for field in ("neither", "skipped", "verified")
            )
            or not isinstance(value.get("transcript", ""), str)
            or len(value.get("transcript", "")) > 60000
            or (value.get("neither", False) and selected)
            or (value.get("skipped", False) and (selected or value.get("verified", False)))
            or (
                not value.get("skipped", False) and not value.get("neither", False) and not selected
            )
        ):
            raise ValueError("Invalid review")
        return {
            "selected": selected,
            "neither": value.get("neither", False),
            "skipped": value.get("skipped", False),
            "verified": value.get("verified", False),
            "transcript": value.get("transcript", "") if value.get("verified", False) else "",
        }

    def save(self, key, value):
        with self.lock:
            review = self.validate_review(key, value)
            previous = self.state["reviews"].get(key)
            self.state["reviews"][key] = review
            try:
                atomic_json(self.path, self.state)
            except OSError:
                if previous is None:
                    self.state["reviews"].pop(key)
                else:
                    self.state["reviews"][key] = previous
                raise

    def public(self, agreements=False):
        with self.lock:
            items = []
            for key in self.state["order"]:
                row = self.rows[key]
                if not agreements and self.priority(row) == 2:
                    continue
                items.append(
                    {
                        "id": key,
                        "audio": "/api/audio/" + key + ".wav",
                        "agreement": self.priority(row) == 2,
                        "options": [
                            {"id": chr(97 + index), "text": row[group[0]]}
                            for index, group in enumerate(self.state["layout"][key])
                        ],
                        "review": self.state["reviews"].get(key),
                    }
                )
            reviews = self.state["reviews"].values()
            return {
                "token": self.state["token"],
                "items": items,
                "total": len(self.rows),
                "disagreements": sum(self.priority(row) < 2 for row in self.rows.values()),
                "reviewed": sum(not review["skipped"] for review in reviews),
                "verified": sum(review["verified"] for review in reviews),
            }

    def summary(self):
        with self.lock:
            comparisons = {}
            for first, second in PAIRS:
                counts = dict.fromkeys(
                    ("first_wins", "second_wins", "ties", "neither", "third_wins", "unjudged"), 0
                )
                counts["identical_outputs"] = sum(
                    row[first] == row[second] for row in self.rows.values()
                )
                for key in self.rows:
                    review = self.state["reviews"].get(key)
                    if not review or review["skipped"]:
                        counts["unjudged"] += 1
                        continue
                    chosen = {
                        engine
                        for index, group in enumerate(self.state["layout"][key])
                        if chr(97 + index) in review["selected"]
                        for engine in group
                    }
                    a, b = first in chosen, second in chosen
                    if review["neither"]:
                        field = "neither"
                    elif a and b:
                        field = "ties"
                    elif a:
                        field = "first_wins"
                    elif b:
                        field = "second_wins"
                    else:
                        field = "third_wins"
                    counts[field] += 1
                comparisons[first + "_vs_" + second] = counts
            return {
                "total": len(self.rows),
                "reviewed": sum(not value["skipped"] for value in self.state["reviews"].values()),
                "verified": sum(value["verified"] for value in self.state["reviews"].values()),
                "disagreements_complete": all(
                    key in self.state["reviews"] and not self.state["reviews"][key]["skipped"]
                    for key, row in self.rows.items()
                    if self.priority(row) < 2
                ),
                "complete": all(
                    key in self.state["reviews"] and not self.state["reviews"][key]["skipped"]
                    for key in self.rows
                ),
                "comparisons": comparisons,
            }


class ListeningServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, study, port, handler):
        path = study.folder / ".listening.lock"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        self.study_lock = descriptor
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.fchmod(descriptor, 0o600)
            super().__init__(("127.0.0.1", port), handler)
        except BaseException:
            self._close_lock()
            raise

    def _close_lock(self):
        if self.study_lock is not None:
            os.close(self.study_lock)
            self.study_lock = None

    def server_close(self):
        try:
            super().server_close()
        finally:
            self._close_lock()


def make_server(study, port=8793):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def allowed(self, write=False):
            host = self.headers.get("Host")
            expected = {
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            }
            if host not in expected:
                return False
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + value for value in expected}:
                return False
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                return False
            return not write or secrets.compare_digest(
                self.headers.get("X-Study-Token", ""), study.state["token"]
            )

        def respond(self, status, body, mime="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                (
                    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                    "connect-src 'self'; media-src 'self'; base-uri 'none'; frame-ancestors 'none'"
                ),
            )
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.allowed():
                self.respond(403, {"error": "Request rejected"})
                return
            route = urlsplit(self.path)
            if route.path == "/":
                self.respond(
                    200,
                    Path(__file__).with_suffix(".html").read_bytes(),
                    "text/html; charset=utf-8",
                )
            elif route.path == "/api/panel":
                self.respond(200, study.public(agreements=route.query == "agreements=1"))
            elif route.path.startswith("/api/audio/"):
                name = route.path.removeprefix("/api/audio/")
                key = name.removesuffix(".wav")
                if not ID.fullmatch(key) or name != key + ".wav" or key not in study.rows:
                    self.respond(404, {"error": "Unknown clip"})
                else:
                    self.respond(200, (study.folder / "audio" / name).read_bytes(), "audio/wav")
            else:
                self.respond(404, {"error": "Unknown route"})

        def do_POST(self):
            if not self.allowed(write=True):
                self.respond(403, {"error": "Request rejected"})
                return
            if self.path != "/api/review":
                self.respond(404, {"error": "Unknown route"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_BODY:
                    raise ValueError("Invalid body size")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Invalid body")
                study.save(data.get("id"), data)
            except (ValueError, TypeError, KeyError):
                self.respond(400, {"error": "Invalid review"})
                return
            except OSError:
                self.respond(500, {"error": "Could not save review"})
                return
            self.respond(200, {"saved": True})

    return ListeningServer(study, port, Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path)
    parser.add_argument("--port", type=int, default=8793)
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        study = Study(args.study)
        if args.summary:
            print(json.dumps(study.summary(), indent=2))
            return
        server = make_server(study, args.port)
    except (ValueError, OSError, KeyError) as error:
        raise SystemExit(
            "Unable to open study. Check local panel, audio and state files."
        ) from error
    print(f"Blind listening is ready at http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
