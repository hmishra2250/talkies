"""Finding a downloaded model asks nobody: transcribing never contacts the network."""

from __future__ import annotations

import os
import subprocess
import sys

LOOK = """
import socket
asked = []
def refuse(host, *_rest, **_options):
    asked.append(host)
    raise OSError("no network here")
socket.getaddrinfo = refuse
from talkies import diarize, meaning, nemotron, parakeet, speech_model, transcriber
transcriber.whisper_installed("small.en")
assert not nemotron.available()
assert not meaning.downloaded()
for look in (lambda: parakeet.model_path("parakeet-tdt-0.6b-v3"), diarize.model_files,
             lambda: speech_model.local_path("small.en")):
    try:
        look()
    except Exception:
        pass
print(asked)
"""


def test_looking_for_a_downloaded_model_never_contacts_the_network(tmp_path) -> None:
    """huggingface_hub 1.27 fetches a list of coding agents from its site, once a day, whenever it
    makes a request's headers: even to look for a file with local_files_only. A process of its own,
    with an empty Hugging Face folder, because the library reads the switch once, when imported."""

    clean = {k: v for k, v in os.environ.items() if not k.startswith(("HF_", "DISABLE_TELEMETRY"))}
    done = subprocess.run(
        [sys.executable, "-c", LOOK],
        env={**clean, "HOME": str(tmp_path), "HF_HOME": str(tmp_path / "hf")},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"
