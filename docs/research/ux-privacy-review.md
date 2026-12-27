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
- [Granola](https://www.granola.ai/updates/delete-parts-of-transcript) describes deleting a source passage and prompting regeneration. This exposes a remaining Talkies gap. Editing the visible text alone cannot remove the same words from audio, an earlier summary or an exported copy.

## Privacy and legal questions for deployment

Local processing reduces the number of recipients. Recording, identification and retention still require separate decisions. This review provides engineering evidence only. Applicable duties depend on jurisdiction, purpose and the party operating the software.

- **Before recording**, explain the purpose, use, access and retention period. The [UK ICO’s meeting guidance](https://ico.org.uk/for-organisations/advice-for-small-organisations/information-security/data-sharing-advice/) also calls for considering less intrusive options. Talkies shows reminders to the operator. It does not notify other attendees or collect their permission.
- **Before identifying people across meetings**, assess the legal basis and safeguards. The [ICO’s biometric recognition example](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/lawful-basis/biometric-data-guidance-biometric-recognition/biometric-recognition/) describes matching speakers with enrolled templates. Illinois [defines voiceprints as biometric identifiers](https://www.ilga.gov/legislation/ilcs/fulltext?DocName=074000140K10). For covered private entities, [section 15](https://www.ilga.gov/legislation/ilcs/fulltext?DocName=074000140K15) includes written notice, a written release and a public retention and destruction policy. An operator’s toggle cannot establish another person’s release.
- **Before promising deletion**, distinguish audio, text, speaker profiles, per-meeting data, chats and external copies. A failed recording can retain audio for retry even with ordinary audio saving off. Turning memory off leaves prior profiles in place. Forget voice removes the reusable named profile and leaves old meeting data intact. Consult the [guide](../guide.md#what-talkies-keeps) for the user controls.

## Next work in priority order

1. **Separate permission to remember voices from audio retention.** The current default enables recognition. Both audio-saving presets can re-enable it. Evaluate explicit opt-in on new installations, a separate way to inspect and remove the owner’s voice, and a migration that preserves existing user choices. Test skipping setup, changing presets and switching memory off mid-call.
2. **Add a pre-call sound check.** Show separate microphone and remote audio activity, the selected source and whether other apps can be heard. Verify with headphones, a muted remote side and another app playing sound. An empty remote track should be visible before the call ends.
3. **Make removal traceable from the source.** Preview affected lines, recordings, generated notes, chat and published copies. Verify that an intentionally removed phrase cannot resurface in local search or regenerated output. Explain every copy beyond local control.
4. **Reconcile interrupted History writes.** A lost response can hide a write the service already completed. Re-read the affected IDs before claiming the batch outcome. Current bulk changes are sequential and report acknowledged writes.

For a usability study, measure time to first successful paste, recovery after an interrupted download, ability to predict what expires, and whether a participant can distinguish a meeting label from a reusable voiceprint. Collect task outcomes with consent and synthetic content. No adoption or conversion claim follows from automated test results.
