# Private mobile drafts

## Native iPhone and Android engines

Talkies uses the TinyASR C API directly from Swift and through JNI on Android. Both use
the same pinned Rust sources, English/Russian/Ukrainian pack and Silero voice detector.
Choose one language per session. There is no automatic language detection. The model and
detector together occupy about 40.5 MB before packaging. No model download runs on a phone.

Follow the [platform build steps](../README.md#developer-builds) to install the required
targets. `--target ios` prepares an arm64 device library and a universal simulator library,
then enables the Xcode configuration in `ios/TinySupport/Artifacts`. `--target macos` prepares
the host library for `mobile/ios/TinySupport/test.sh`. `--target android` links 16 KiB-aligned
arm64-v8a and x86_64 shared libraries with the Android NDK and also builds the WebView fallback.

Native drafts stream a saved 16 kHz mono WAV through a single session in 100 ms frames.
Only committed words and replacements form the saved result. The foreground preview reads
a growing file separately and shows a short, revisable tail. It never replaces a saved draft.
Use a synthetic or public WAV for tests because the diagnostic prints recognized speech.

## Limits of the pinned source

The source pinned in `sources.json` predates fixes that upstream merged on 1 January 2027.
With it, a clip of about one second can return no words, the first word after a sentence can
be lost, and long sound without words can use more and more memory. The iPhone app stops a
draft or preview when less than 300 MB is left to it, so the recorder keeps running. The saved
recording is not affected by any of these.

Revision `82df8aaa266baacd80f54f80459028dd24e55b31` contains the fixes. Of the files listed
in `sources.json` only these differ, and the C header is unchanged:

| File | SHA-256 |
| --- | --- |
| `src/file.rs` | `4bf9c5f4dd4ed0929f7fea995fa19e551e056d09cbaa37acc27302e5bb241b88` |
| `src/model.rs` | `6722eedbeea4b898db950e3206e13d3ea64d3616c85bd2bc83e57813c3b0f14b` |
| `src/session.rs` | `6127a2d5a219568f2c8b6fa99046f0512b6373faa74b0d261d82afd190e3c0e1` |
| `src/text.rs` | `d6a6efc8849daacac4c781c9feeaad2f6a7080c06b3ed573cb8eb38a2f73117a` |

To move, change the revision and those hashes in `sources.json` and the revision in
`THIRD_PARTY_NOTICES.txt`. Then, before and after the move:

1. Build `--target macos` and run `mobile/ios/TinySupport/test.sh`. Build `--target android`
   and run `test-engine.cjs`, which needs speech longer than a second and 40 characters of text.
2. Count empty drafts for public or synthetic clips cut to 0.5, 1 and 1.5 seconds.
3. Record peak memory for two minutes of a looped 60 ms voiced sound and for an hour of silence.

Talkies does not call TinyASR's language detection (`tinylid_*`). An
[open upstream report](https://github.com/dkaraush/tinyasr/issues/176) describes a buffer
overflow there. Keep it unused until that is settled.

## Android WebView compatibility

This packages TinyASR as a single-threaded SIMD128 WebAssembly module with no host imports.
The recognition model is copied from application assets. Audio stays inside the app's isolated
WebView. The app supplies mono 16 kHz signed 16-bit PCM in segments of at most 30 seconds.
Each segment starts a fresh streaming session with beam width 4. Segment boundaries can cut
sentences, and this small model can mishear names. The saved recording remains available for
higher-quality desktop processing.

## WebAssembly build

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
WebAssembly embeds Silero VAD. The native library uses a separate detector file. The bundled `LICENSE`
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
