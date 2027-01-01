#!/bin/bash
# Fetch only public, pinned runtime and model artifacts. No credentials required.
set -euo pipefail
script_dir="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
export TALKIES_NANO_SUPPORT="$script_dir/NanoSupport"
python3 - <<'PY'
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

support = Path(os.environ['TALKIES_NANO_SUPPORT'])
cache = Path(os.environ.get('TALKIES_NANO_CACHE', Path.home() / 'Library/Caches/Talkies/mobile-nano'))
cache.mkdir(parents=True, exist_ok=True)
artifacts = support / 'Artifacts'
artifacts.mkdir(parents=True, exist_ok=True)

def verified(path, digest):
    if not path.is_file():
        return False
    with path.open('rb') as stream:
        value = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest() == digest

def fetch(name, url, digest, local=None):
    destination = cache / name
    if verified(destination, digest):
        return destination
    temporary = destination.with_suffix(destination.suffix + '.part')
    if local:
        source = Path(local).expanduser()
        if not verified(source, digest):
            raise SystemExit(f'Local {name} does not match the pinned SHA-256')
        shutil.copyfile(source, temporary)
    else:
        subprocess.run(['curl', '--fail', '--location', '--retry', '2', '--connect-timeout', '20', '--max-time', '1200', '--output', str(temporary), url], check=True)
    if not verified(temporary, digest):
        raise SystemExit(f'{name} checksum failed; no artifact installed')
    temporary.replace(destination)
    return destination

archive = fetch('TranscribeCpp-0.6.0.xcframework.zip',
    'https://github.com/handy-computer/transcribe.cpp/releases/download/v0.6.0/TranscribeCpp.xcframework.zip',
    'f28118bb9223a5165319fff039af5ba0c8d645b55840ea9644c7d9ca88363ccd',
    os.environ.get('TALKIES_NANO_FRAMEWORK_ARCHIVE'))
model = fetch('cohere-nano-Q4_K_M.gguf',
    'https://huggingface.co/handy-computer/cohere-transcribe-2.0-nano-gguf/resolve/e964315c3683c5c767418452ccce0819f455ac11/cohere-transcribe-2.0-nano-Q4_K_M.gguf',
    '96685bb54510d43e6cd7c729d02931a232466721cc4de3cec5d5d4f3438bcf81',
    os.environ.get('TALKIES_NANO_MODEL'))
with tempfile.TemporaryDirectory(prefix='nano-', dir=artifacts) as name:
    staging = Path(name)
    with zipfile.ZipFile(archive) as zipped:
        for entry in zipped.infolist():
            target = (staging / entry.filename).resolve()
            if not target.is_relative_to(staging.resolve()):
                raise SystemExit('Unsafe archive path')
    # ditto correctly recreates symlinks in the macOS slice.
    subprocess.run(['ditto', '-x', '-k', str(archive), str(staging)], check=True)
    source = staging / 'TranscribeCpp.xcframework'
    if not (source / 'ios-arm64/CTranscribe.framework/CTranscribe').is_file():
        raise SystemExit('Missing native iPhone runtime')
    target = artifacts / source.name
    if target.exists():
        shutil.rmtree(target)
    source.replace(target)
    staged_model = staging / 'nano.gguf'
    shutil.copyfile(model, staged_model)
    staged_model.replace(artifacts / 'nano.gguf')
print('Verified native iOS 16+ runtime and 335 MB Cohere Nano Q4 model prepared.')
print('Build from mobile/ios with -xcconfig NanoSupport/Nano.xcconfig.')
PY
