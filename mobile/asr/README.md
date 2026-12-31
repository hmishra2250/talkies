# Private mobile drafts

This packages TinyASR as a single-threaded SIMD128 WebAssembly module with no host imports.
The recognition model is copied from application assets. Audio stays inside the app's isolated
WebView. The app supplies mono 16 kHz signed 16-bit PCM in segments of at most 30 seconds.
Each segment starts a fresh streaming session with beam width 4. Segment boundaries can cut
sentences, and this small model can mishear names. The saved recording remains available for
higher-quality desktop processing.

The language is explicit. English is the default. Russian and Ukrainian use the same bundled
pack when selected. There is no automatic language identification.

## Build

Install a Rust toolchain with `cargo`, its `wasm32-unknown-unknown` standard library and the
bundled `rust-lld` linker. A normal rustup installation can add the target with
`rustup target add wasm32-unknown-unknown`. Python 3.11 or newer supplies the asset build script.

```sh
python3 mobile/asr/build.py
```

The first build retrieves the exact upstream source revision and model files pinned in
`sources.json` and `build.py`. Every source and expanded model must match its SHA-256.
Downloads are build inputs only. No model is downloaded at application runtime. The cache
lives alongside the repository under `talkies-lab/mobile-build/asr`. Use `--cache` to change it.
An existing pinned source checkout and expanded models can be supplied without downloading.

```sh
python3 mobile/asr/build.py --runtime ../talkies-lab/tinyasr-30/runtime \
  --models ../talkies-lab/tinyasr-30/models --rustc /path/to/rustc
```

Homebrew Rust can have an incompatible crate metadata identity despite reporting the same
version as an official Rust standard library. Use the compiler and target from the same
installation. The local Mac validation used official Rust 1.96.1 and its official wasm target
installed into `talkies-lab/mobile-build/rust-wasm`, with the Homebrew `cargo` frontend.
The compiler archive SHA-256 is
`9b548f0665f85f3c7fd45165611e3dea79f048c69d163be193986310d204fc2c`
and the wasm standard library archive SHA-256 is
`0504b6fd6ec756ab5c32d35d8c9baf16138d9a7ed748c60db6c298c298c8bf01`.
Both archives came from `https://static.rust-lang.org/dist/` and were checked against its
published checksums. No developer directory or system Rust installation was changed.

Generated assets are ignored by Git under `mobile/android/app/src/main/assets/asr`.
Run this build before packaging Android. `build.json` records their hashes and compiler.
The module embeds Silero VAD so no fifth runtime asset is required. The bundled `LICENSE`
contains recognition/runtime Apache-2.0 terms, Silero's MIT notice and Rust's notice.

## JavaScript API

Load `engine.js` from the app's own isolated page, then call
`await loadModel(wasmBytes, modelBytes, language)` where both inputs are `Uint8Array` and
`language` is `en`, `ru` or `uk`. The language argument defaults to `en`.
Call `transcribe(pcm)` with an `Int16Array`. It synchronously returns UTF-8 transcript text.
An unsupported model, unavailable SIMD128, oversized segment or missing memory raises an
error for the caller to surface. The memory ceiling is 512 MiB, which is an upper allocation
limit rather than a measured device footprint.

## Verify

```sh
node mobile/asr/test-engine.cjs
node mobile/asr/test-engine.cjs /path/to/public-mono-16k-pcm16.wav
```

Checks cover no host imports, malformed model rejection, concurrent loading, input constraints,
silence, actual speech and independence of later recognition sessions. Use a public or synthetic
fixture because this diagnostic prints its transcript. This is host validation. Battery,
WebView memory, interrupted playback and recognition speed still need physical-phone tests.
