# Optional native Nano build

Apple on-device speech is available in a clean checkout. The prepared project also offers
native TinyASR. Adding Nano keeps both options and lets you refine an English draft using
the original WAV. Review the result before saving over an existing transcript.
This profile bundles Cohere Nano Q4_K_M and transcribe.cpp 0.6.0. It adds about 335 MB of
model data and needs physical iPhone testing for memory, battery and transcription quality.
The runtime uses CPU inference so a requested draft does not depend on a foreground Metal
session. Long recordings are read in bounded 25-second pieces, ending at quiet points.
Cancelling the detail view stops further work and requests native cancellation.

Run `./prepare-nano.sh` in `mobile/ios`, then build with Xcode using
`-xcconfig NanoSupport/Nano.xcconfig`. The project includes an optional embedding script
that does nothing without this configuration. No weights, framework or credentials are
committed. Set `TALKIES_NANO_MODEL` and `TALKIES_NANO_FRAMEWORK_ARCHIVE` to reuse local files.
The script still verifies both against their pinned SHA-256 digests.

The model revision is `e964315c3683c5c767418452ccce0819f455ac11` from
[Handy's conversion](https://huggingface.co/handy-computer/cohere-transcribe-2.0-nano-gguf/tree/e964315c3683c5c767418452ccce0819f455ac11).
The original [Cohere Nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano)
weights use Apache-2.0. `LICENSE.Cohere` contains that license. The runtime archive carries
its MIT license and ggml, miniz and Silero notices. The embedding script copies those
notices into the application beside the model license.

Supported model languages are Arabic, Chinese, Dutch, English, French, German, Greek,
Italian, Japanese, Korean, Polish, Portuguese, Spanish and Vietnamese. Model auto-detection
selects the language. Keep the audio to review technical terms and important actions.

The baseline app and this profile require no network inference. Downloading the public
artifacts happens on the developer's Mac during preparation, before app installation.

After preparation, run `NanoSupport/test.sh /path/to/fixture.wav` on the Mac. This compiles
the same Swift engine against the archive's macOS framework and exercises invalid WAVs,
unknown RIFF chunks, cancellation before and during inference, and a complete native run.
It establishes the Swift/C boundary and desktop operation. Build and record on an iPhone
before claiming mobile runtime performance or reliable capture.
