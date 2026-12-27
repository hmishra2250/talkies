# Talkies UX and privacy review

27 December 2026 · Desktop app · Mac and Linux

**Keep the first dictation account-free.** The most consequential problems appeared after an interruption or a change of mind. A failed save could look successful, a model download error could disappear, and disabling voice memory could leave recognition running. These are the cases to test in a product demo and before release.

## What we checked

We traced first run through a saved meeting, then repeated actions with unavailable services, delayed responses, changed settings, partial writes and existing data. We used service tests, the window’s JavaScript harness and Chromium renders with synthetic data. Desktop and narrow checks covered setup, Speech, Privacy, Meetings and a failure-only Insights page. They do not establish native permission behavior, screen-reader usability or performance on a real call.

We compared official product documentation with earlier local captures. The Superwhisper captures covered setup and two result views, Vibe covered download and the dashboard, and Buzz covered import progress. We did not run a new speech benchmark, test paid plans or infer completion rates from the captures.

## Findings and changes

| User task | Where it went wrong | Change and how to check it |
| --- | --- | --- |
| Start without an account | A search for sign-in help could lead users toward startup or unrelated assistant settings. | Search Help for “signup”, “login” or “password”. It explains local access and links to optional assistant choices. Open at Login remains a system startup preference. |
| Finish or skip setup | The page could close before a progress write succeeded, or lock up if it stalled. An empty status could look ready. | Refuse the save or hold it for eight seconds. The rehearsal stays in place, completion becomes available again and double clicks issue one request. With no model status, the app waits. |
| Choose a model | A working fallback concealed the preferred download and its failure. A temporary settings error could erase known choices. | Interrupt a preferred download while an older model works. Speech names the active model, shows the download size and offers retry. Search also finds Nano and Cohere. Model defaults are unchanged. |
| Manage History | After a partial discard or restore, the user could lose track of completed changes or lose Undo. A second confirmation could repeat permanent deletion. | Refuse the second item. Confirmed changes are reflected, remaining items stay selected and recoverable changes have Undo. Permanent deletion reports completed work, failures and surviving published pages together. |
| Understand Insights | Early failures disappeared from all-time stats. Following the failure count mixed dictations with other types of recordings. A loading error could leave a spinner. | A history with just two failed dictations shows two failures. Follow the link to those dictations and switch to All to inspect other failures. Check the displayed dates and retry a failed range. |
| Record a meeting | A local recording indicator did not explain whether remote participants were notified. Some cloud controls stayed visible with sending disabled. | Review the notice by Record and in automatic recording settings. Toggle Never send anything while typing. Cloud actions disappear, local actions remain and the note and chat fields keep their text and focus. |
| Review transcripts and sessions | A queued search could run after Escape or on a different meeting. Clear chat could suggest deletion at the provider. | Clear search in corrected text and check the original citation. Clear chat explains local session cleanup even after switching assistants. Previously sent material is outside this action. |
| Control recognition | Turning memory off did not cover every profile, including the user's voice. Case variants of accented names could survive Forget. | Disable memory during speaker separation. A previously loaded profile is ignored. New labels omit voiceprints and clear matches by speaking time retain manually assigned names. Forget handles Unicode case variants, including samples on discarded items. |
| Decide what to keep | A preset could imply all text was kept even with a separate dictation expiry timer. Failed audio, old profiles and external copies were easy to overlook. | Set text expiry to one week and select Keep audio. Check the folder exception and actual expiry in Help, setup and Privacy. Only the text affects new successful recordings. |

Reproducible coverage includes the [setup tests](../../tests/test_web_setup.py), [model selection](../../tests/test_model_choice_ux.py), [bulk actions](../../tests/test_discarding_many.py), [Insights](../../tests/test_web_insights.py), [meeting controls](../../tests/test_web_meeting_privacy.py), [chat sessions](../../tests/test_web_chat.py), [privacy choices](../../tests/test_privacy_choices.py) and [speaker memory](../../tests/test_voice_memory.py).

## What the comparisons changed

- [Superwhisper setup](https://superwhisper.com/docs/get-started/quickstart) makes permissions and practice visible. Its [History and Stats](https://superwhisper.com/docs/get-started/history) separate reprocessing and dictation measurements. Talkies should keep practice recoverable and let users open precisely the records a number counted.
- [Wispr Flow](https://docs.wisprflow.ai/articles/9609615338-private-cloud-sync-and-data-sharing-preferences-in-wispr-flow) separates local history, cloud storage and sharing. [MacWhisper](https://docs.macwhisper.com/article/58-setting-up-ai-providers-in-macwhisper) distinguishes transcription from an assistant provider. [Vibe](https://thewh1teagle.github.io/vibe/privacy_policy.pdf) documents optional processing separately from local transcription. Talkies now names the exceptions near the settings users act on.
- [Otter](https://help.otter.ai/hc/en-us/articles/360047733414-Delete-a-conversation) shows its 30-day recovery window and distinguishes permanent deletion. Talkies uses Discarded with separate retention rules. Borrow the clarity of the consequence without introducing a new automatic deletion deadline.
- [Granola](https://www.granola.ai/updates/delete-parts-of-transcript) describes deleting a source passage and prompting regeneration. The new Talkies removal flow previews exact matches and clears related local material. An ordinary correction leaves audio and earlier copies available.

## Privacy and legal questions for deployment

Local processing reduces the number of recipients. Recording, identification and retention still require separate decisions. This review provides engineering evidence only. Applicable duties depend on jurisdiction, purpose and the party operating the software.

- **Before recording**, explain the purpose, use, access and retention period. The [UK ICO’s meeting guidance](https://ico.org.uk/for-organisations/advice-for-small-organisations/information-security/data-sharing-advice/) also calls for considering less intrusive options. Talkies shows reminders to the operator. It does not notify other attendees or collect their permission.
- **Before identifying people across meetings**, assess the legal basis and safeguards. The [ICO’s biometric recognition example](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/lawful-basis/biometric-data-guidance-biometric-recognition/biometric-recognition/) describes matching speakers with enrolled templates. Illinois [defines voiceprints as biometric identifiers](https://www.ilga.gov/legislation/ilcs/fulltext?DocName=074000140K10). For covered private entities, [section 15](https://www.ilga.gov/legislation/ilcs/fulltext?DocName=074000140K15) includes written notice, a written release and a public retention and destruction policy. An operator’s toggle cannot establish another person’s release.
- **Before promising deletion**, distinguish audio, text, speaker profiles, per-meeting data, chats and external copies. A failed recording can retain audio for retry even with ordinary audio saving off. Turning memory off leaves prior profiles in place. Forget voice removes the reusable named profile and leaves old meeting data intact. Consult the [guide](../guide.md#what-talkies-keeps) for the user controls.

## Follow-up to PR #17

PR #17 merged while this follow-up was underway. These changes address the priorities from the review. The checks below describe the expected behavior with synthetic meetings.

| Decision | User experience | What to verify |
| --- | --- | --- |
| Make voice recognition opt-in | Fresh configurations start with voice memory off. Audio choices never switch it on or off. Setup and Meetings expose a separate control. Forget my voice removes the owner's saved samples and turns recognition off. | Skip setup, choose each audio preset, then check an existing configuration with an explicit setting. Test a contact named “You” separately from the owner. Older installations can already have a saved value of true. |
| Test both audio sources | Check sound listens to the microphone and call input for up to 20 seconds. It shows activity and the selected sources without saving the sound. | Play only one source at a time, then leave the page or begin recording. A system output can include unrelated apps. On Linux with PyAV, the check requires ffmpeg to read the selected devices with a bounded wait. |
| Ask before recording | The window shows a participant notice that can be edited and copied, along with the audio source, retention and recognition choices. An operator confirms each manual start in this flow. Unattended settings require a separate confirmation. | Cancel, change a setting in another window and try again. Check the notice before sharing. CLI, tray and configured automatic starts can bypass the dialog. No message goes to attendees automatically and the app collects no participant release. |
| Redact a phrase | A saved meeting previews all exact, case-sensitive replacements. Confirmation removes the linked recording and Markdown file in full, plus timed text, generated and manual notes, chat, speaker samples from this meeting and linked to-dos. The remaining text can be searched again. | Reject outdated previews. Check local search, Undo and the next startup. Review shared files, failed cleanup and published pages. Separate spellings, exports, backups, original imports and provider copies require separate action. |
| Reconcile interrupted History changes | After a lost response, the window checks the affected item's status. It stops on an unknown result and keeps Undo for confirmed reversible changes. | Lose the response after a write, then lose the status check. A missing row cannot prove that every file and chat session was removed. Never repeat permanent deletion automatically. |

### Sound check experiment

On Linux we ran the sound check through two isolated PulseAudio virtual devices and ffmpeg.
Each case started with silent inputs. We sent a generated tone through one device at a
time and checked both meters. No physical microphones, speakers or actual calls were involved.

| Input receiving a tone | Microphone peak | Call peak | Seconds to close both capture streams after Stop |
| --- | ---: | ---: | ---: |
| Neither | 0 | 0 | 0.124 |
| Microphone only | 0.970 | 0 | 0.128 |
| Call only | 0 | 0.906 | 0.131 |

All three cases matched the expected channel. No WAV files appeared. These are readings
from a single run with synthetic inputs. They establish channel separation in this setup.
Real hardware, Bluetooth routing, macOS permissions and conferencing apps still need a live test.

### Remaining usability and privacy work

- Test the complete flow with assistive technology and real permission dialogs on both platforms, including headphones and a silent remote track.
- Evaluate a migration prompt for earlier installations where a saved voice-memory preference may have come from an audio preset. Preserving a setting cannot establish how it was chosen.
- Consider selective muting of a time range and reviewed regeneration of related notes. The current operation sacrifices the full linked audio and notes to avoid leaving the original passage available for replay or transcription.

For a usability study, measure time to first successful paste, recovery after an interrupted download, ability to predict what expires, and whether a participant can distinguish a meeting label from a reusable voiceprint. Collect task outcomes with consent and synthetic content. No adoption or conversion claim follows from automated test results.
