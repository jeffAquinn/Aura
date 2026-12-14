# ChatView dictation · acceptance and audit

**Hold Ship.** The signed baseline, a source check, and a microphone trial answer different questions. Release requires a reviewed revision, a matching bundle, the Mac scenarios and the paired observations below.

## What the running Mac has

On 14 December 2026 the running process (PID 64927) pointed to `app/build/Aura.app` version 0.7.2 (10). The signature verified. Its arm64 UUID `B03A14F1-A74A-305F-875A-D24E6D7B8621` matched the local release executable. The bundle names this checkout but lacks a revision stamp. The last change to app sources was `2bd5ab4`. HEAD `c51dd4e0fe9745042c04b88f61961c35a440334a` differs only in the packet manifest. This is consistent with the build, without proving its precise commit.

The editable Vault copy lacks Whisper. The read-only Aura_Source copies of ChatView, Whisper, WhisperInput and the packaging script matched the checkout byte for byte. Use this checkout for repair. The local file-based Whisper runner is separate from the active native streaming bridge. The latter loaded the installed ggml-medium.bin on CPU in 444 ms in a standalone probe. That measures model loading only. The Mac reported macOS 27.2.1 (26B131), deployment target 26.0 and CoreAudio default input ID 0 (unknown) in the probe. Confirm the selected device in Aura before testing.

## Benchmark and findings

[ChatGPT Dictation](https://help.openai.com/en/articles/12168547-voice-dictation-faq) returns editable text before Send. Its audio goes to OpenAI for processing. [ChatGPT Voice](https://help.openai.com/en/articles/20001274-chatgpt-voice) adds a spoken exchange. This cycle covers one draft. Keep existing system and Kokoro replies, HOL commands and chat APIs separate. Use synthetic phrases for ChatGPT and obtain consent before that trial.

Apple Speech reported en-US available with on-device support on this Mac. A future Apple path must check support before [requiring local recognition](https://developer.apple.com/documentation/speech/sfspeechrecognitionrequest/requiresondevicerecognition). The existing native Whisper path only needs microphone authorization. Adding a Speech permission or a second engine would not fix the following baseline defects.

- ChatView interprets a final “send” or “delete” as an action. A recognition error can submit or erase the current draft.
- The live preview covers only a recent window. It replaces composer text, and the draft gate rejects the final result after a user edit. Keep previews separate from the editable draft.
- Capture, session cleanup and suspended inference share mutable callbacks across attempts. Cancellation followed by restart can let an old callback or cleanup affect the next recording.
- Stop closes the tap, but the native sample vector persists until reset. A lost input or missing final transcript needs a visible failure. Validate release separately from transcript quality.
- The bridge fixes the recognition language to English. This audit makes no accuracy claim for other languages. Test playback bleed from spoken replies before considering live conversation.

## Offline command

Run `python3.11 scripts/check-dictation.py` at the repository root, or `python3 Aura/scripts/check-dictation.py` from its parent. The supplied wrapper sets `name` instead of `__name__` and omits `__file__`. Exercise it separately and confirm it prints the success line. Use the same source tree in the Python check container. The editable snapshot cannot prove a production integration it lacks.

Record the exact revision, working diff identity, exit code and output. Missing integration must fail with “Dictation integration is missing”. The check inspects source strings. It cannot prove runtime behavior or sign-off. On macOS also run `swift test --package-path app --filter 'DictationTests|WhisperTests'`.

## Packaged Mac scenarios

Record the date, reviewer, Git SHA, clean/dirty status and diff hash, signed executable hash and UUID, macOS build, Aura version, model, selected input name and route, permission state and test results. Build from the reviewed revision with `scripts/build-app.sh`, verify with `codesign --verify --deep --strict app/build/Aura.app`, then match the running path and bundle. Do not replace an active session. Use disposable drafts only.

1. **R1 · Access.** On a fresh permission profile press Dictate. Check the prompt appears only on request. Deny, then retry after granting access in Settings. Test absent model and absent input in an isolated setup. Require an actionable error, no network fallback, no new chat turn and unchanged draft.
2. **R2 · Edit and send.** Start with “Agenda ”. Speak, type “today” during capture, stop and type punctuation while transcribing. Require recording and transcribing indicators, accessible Stop and Cancel, release of the input on Stop and one final insertion after the latest edit. Say “send” and “delete” separately. Both must be ordinary text. Edit the result and explicitly press Send once. Verify one turn and no earlier submission.
3. **R3 · Interrupt.** Cancel during preparation, capture and final decoding. Repeat with silence, device unplug, input change, timeout, panel hide, new chat, opening a saved chat, deleting the current chat and immediate restart. Check the microphone indicator and the draft after late callbacks. No stale text, accidental send, dangling capture or cross-chat insertion is acceptable. Check HOL separately to ensure ChatView cancellation does not cancel its recording.
4. **R4 · Privacy.** With networking disabled after model installation, dictate without sending. Verify the mic indicator clears, no raw audio file appears in the app data directory, Vault or temp storage, and no audio or transcript appears in logs or outbound requests. Inspect capture stop, queued buffers and native reset with a debugger. Releasing a buffer does not imply secure memory erasure.
5. **R5 · Paired comparison.** Use the same physical mic, distance, Mac, gain, language and room. Disable spoken replies. Alternate order for three repetitions per row. Use identical background playback and level for both noisy trials. Do not send either draft. Time Stop to the first editable final text using the same clock or video frame rate. Compare before corrections. Record verbatim synthetic results, substitutions, deletions, insertions, exact name matches and median latency per condition. Normalize case and punctuation consistently. Report word error rate as (substitutions + deletions + insertions) / reference words. Review any omissions, false commands or regressions with Aura before Ship.

| Condition and reference | Aura, no hint | Aura, with names hint | ChatGPT |
| --- | --- | --- | --- |
| Quiet · “Ask Aura and Trinity to review the Synthesis recipe.” | 3/27 (11.1%), 1.43 s. “Aura” heard as “Orin” in all three | 0/27, 1.50 s. All names exact | 5/27 (18.5%), 0.02 s. “Aura” heard as “her”/“Asker” |
| Pause two seconds after Friday · “Move the meeting to Friday and invite Neo.” | 0/24, 1.40 s | 0/24, 1.45 s | 8/32 (25.0%), 0.02 s. One take came back empty |
| Background chatter · “Add three green apples to the grocery list.” | 0/24, 1.40 s | 0/24, 1.47 s | 9/24 (37.5%), 0.02 s. Took in the chatter (“So I was three green apples…”) |

Errors are word errors over reference words; latency is the median from Stop to the first editable text. ChatGPT's 0.02 s means its text was already in the box when Stop was pressed: it transcribes while you speak.

**Method (14 December 2026).** No person spoke. macOS read each sentence aloud in the Samantha voice through the Mac mini Speakers (`say -a 70`), and the Bluetooth Beats Solo³ microphone, the Mac's only input, picked it up for both apps. Chatter was the Daniel voice at 35% volume over the same speakers. A harness pressed each app's own Dictate and Stop controls through Accessibility, waited 2.5 s after recording began (the Bluetooth mic needs it to wake), and read the box every 20 ms. Three takes per condition, alternating which app went first. Send was never pressed in either app. The ChatGPT app is the desktop ChatGPT app with its own dictation, with the user's consent to send the audio.

**Failures kept in the record.** Aura: one take ended with “Aura did not receive microphone audio” on the first try after ChatGPT had used the mic; the retry worked (a finding, below). ChatGPT: one pause take came back empty and another never began recording twice; two replacement takes were added, so its pause row has four scored takes.

**Changes from the trial.** (1) Whisper now receives a short vocabulary prompt, “Aura, Trinity, Neo, Synthesis.” (`Whisper.swift`, bridge `aura_whisper_set_prompt`), which fixed the name in every take. (2) Silent takes put Whisper's “[BLANK_AUDIO]” or “[silence]” into the draft in three of three; `Dictation.spoken` now removes such markers in the shared engine, so neither chat dictation nor the HOL Terminal's live transcription shows them, and a take with nothing else is “No speech recognized”. Rechecked live: three silent takes left the box empty. (3) At the user's request, the box now looks like ChatGPT's while dictating: cancel, a live waveform of the mic, and stop, all inside the box; the draft returns with the words after Stop. Typing during the recording is no longer possible (R2 amended by the user). Checked live with the Beats mic: the waveform followed the voice, “Transcribing…” showed in place, and the sentence arrived in the box unsent.

**Code review (medium, 14 December 2026).** Three confirmed and fixed, each with a test that fails without the fix: (1) on silence Whisper could write the names hint back into the draft; a transcript of nothing but the hint's names now counts as no speech, in the chat and the HOL Terminal; (2) a mic now has 8 s, not 3 s, to deliver its first audio before “did not receive microphone audio”, which is the likely cause of the trial's one failed first take; (3) while the chat was recording, the HOL Terminal showed an enabled stop button that did nothing; it now shows the mic as in use by the chat. Three kept as designed and left for Aura: the 45 s limit on the final decode (R3), ending a take when the input device changes (R3, fail closed), and cancelling a take when the shown conversation is replaced, which includes a reconnect that restores the server's chat into an empty one.

**Zero-audio takes, diagnosed and fixed (after round 1).** Spaced takes on the signed 4f6e816 build got no audio in 7 of 16 (“0 tap callbacks”), with no other app using the mic. The app's own log showed why: when the Beats switch to their headset profile just after the engine starts, AVAudioEngine logs “iounit configuration changed > stopping the engine” within 15 ms and posts a configuration-change notification. Every failed take had that stop; no successful one did. Nothing in Aura listened for it, so the take stayed silent. The capture now restarts the engine on that notification: on the same input, or on the current input only if it is the same microphone (same device UID) back under a new ID, never another mic; at most three restarts a take, and a restart cannot run in a later take. A code review of the restart found those three limits missing in the first version (another mic could be taken; a HOL mic change could be undone by a restart; a late restart could act on the next take); each is fixed, `CaptureRestartPolicy` has a test that fails without it, and the source check requires the HOL device update. After the fix: 8 of 8 spaced takes transcribed correctly, and the one that hit the self-stop was restarted 520 ms later and kept its words. `scripts/check-dictation.py` now fails if the restart is removed. The 8 s first-audio grace stays, but it did not cause or fix these failures.

## Evidence log

Baseline `c51dd4e` · Both handoff commands exited 1 before file creation with the expected missing-integration and missing-acceptance-files assertions. With the offline check installed and production unchanged, Python 3.11 exited 1 with “Dictation integration is missing” for the new draft boundary. No user audio was captured. The existing bridge and model probe is not a packaged microphone trial.

## Local review candidate · 14 December 2026

**Decision · HOLD.** This is an uncommitted repair to the live source path. The installed app and original executable hash were unchanged. Run `AURA_DICTATION_REVIEW=1 scripts/build-app.sh` to build the separate candidate. Its signed Info.plist records `AuraSourceRevision` with a dirty suffix for local app changes. For a release decision, rerun against the reviewed commit and a clean build.

| Evidence | Observation |
| --- | --- |
| Source | `c51dd4e0fe9745042c04b88f61961c35a440334a-dirty`. Changed production input digest `8aa9946e66e4993774be55951b8f65ae66cf05df03b1eb162547e77922221a0e`. SHA-256 over the sorted changed app source and build script paths, each followed by NUL and the binary SHA-256 of its contents. |
| Review bundle | `app/build/DictationReview/Aura.app`. Deep strict signature passed. UUID `658B558B-7CBF-38CA-89A9-AA549D592677`. Executable SHA-256 `6f8e4b6c5e40eb5396baf142b0a5036c9197a98be1d57b2ec3bc318340a7be13`. |
| Offline checks | Both handoff wrappers and the direct Python 3.11 check exited 0. Output began “PASS: local Whisper packaging”. Five isolated edits were rejected individually, covering loss of the mic key, forced Send, lost final callback, skipped reset and network access. Local Python only. The separate Create container has not run them. |
| Swift checks | Initial run exited 1 on the missing Dictation type and timeout injection. After implementation `swift test --package-path app` exited 0 with 361 core and 65 UI tests. The new tests use injected audio, permission results and recognition. |
| Live evidence | Paired comparison done on 14 December 2026 (R5 above). |

### Synthetic decoder probe

Local macOS Samantha generated the three reference sentences. The pause used a 2,000 ms speech marker. The third clip was quiet. Converted each to 16 kHz mono and called the review bundle’s native bridge once per clip using six threads and an already loaded medium model. Timed the final decode only. The clips bypassed capture, ChatView and the editable field.

| Condition | Clip duration | Decode | Transcript |
| --- | ---: | ---: | --- |
| Names | 3.236 s | 1.340 s | Ask Aura and Trinity to review the synthesis recipe. |
| Pause | 4.509 s | 1.285 s | Move the meeting to Friday and invite Neo. |
| List in quiet | 2.470 s | 1.311 s | Add three green apples to the grocery list. |

Zero word errors after case and punctuation normalization. The recognizer lowercased “Synthesis”. No conclusion about natural speech, noise robustness, relative performance or Stop-to-draft latency follows from three synthetic clips.

### Requirements and change scope

- **R1 touched** in `WhisperInput.swift:231` and `scripts/build-app.sh`. The existing microphone permission and local engine are reused. Native startup and error paths have source and fixture coverage. Real OS permission behavior remains pending.
- **R2 touched** in `ChatView.swift:2110,2296` and `Dictation.swift:5,15`. One final decode follows Stop. The handler appends to the current draft. The terminal command parser stays separate. Check focus and VoiceOver on the packaged app.
- **R3 touched** in `WhisperInput.swift:287,316,360`, `ChatStore.swift:123,763,812,1110`, `AuraApp.swift:330` and `DictationTests.swift`. Attempts have a unique ID and a bounded queue. Capture is limited to two minutes. The final wait is limited to 45 seconds. Input changes and a stalled tap fail closed. A native decode already executing may finish after cancellation. Its result is discarded and its native buffer resets when the call returns.
- **R4 touched** in `Dictation.swift:15`, `WhisperInput.swift:231` and `scripts/check-dictation.py`. No new network transport, audio file writer, chat route, permission grant or credential was introduced. No secret found in the added lines. Physical mic release, runtime tracing and silence in a noisy room remain unverified.
- **R5 done** on 14 December 2026, results above. Aura matched or beat ChatGPT in every condition once the names hint was added; ChatGPT shows text sooner because it transcribes while you speak.

**Scope against the handoff.** Aura's plan (Vault chat “2026-12-14 1004 Do a comprehensive audit of our current”, two tickets) scoped six paths: `scripts/check-dictation.py` and `docs/specs/dictation-acceptance.md` (ticket 1), `app/Sources/AuraUI/ChatView.swift`, `app/Sources/AuraKit/Dictation.swift`, `app/Tests/AuraKitTests/DictationTests.swift` and `scripts/build-app.sh` (ticket 2). The change touches fifteen:

| Path | In the handoff | Why it changed |
| --- | --- | --- |
| `scripts/check-dictation.py` | yes | The offline source check; now also requires the engine restart. |
| `docs/specs/dictation-acceptance.md` | yes | This record. |
| `app/Sources/AuraUI/ChatView.swift` | yes | The composer: dictate, the ChatGPT-style recorder, the waveform. |
| `app/Sources/AuraKit/Dictation.swift` | yes | Appending to the draft, dropping non-speech markers, one decode per take. |
| `app/Tests/AuraKitTests/DictationTests.swift` | yes | Dictation tests. |
| `scripts/build-app.sh` | yes | The source revision stamp and the separate review build. |
| `app/Sources/AuraKit/WhisperInput.swift` | no | Owns the microphone and the dictation lifecycle: start, Stop, cancel, time limits, the stall watch, the first-audio grace, the engine restart after a Bluetooth profile switch. Dictation cannot be built without it. |
| `app/Sources/AuraKit/ChatStore.swift` | no | The dictation context, so a take cannot reach a replaced chat. |
| `app/Sources/Aura/AuraApp.swift` | no | Hiding the panel cancels a take. |
| `app/Sources/AuraKit/Whisper.swift` | no | The names hint, its echo filter and the marker filter, in the engine the chat and the HOL Terminal share. Changes HOL transcription too. |
| `app/Vendor/AuraWhisperBridge/aura_whisper_bridge.cpp`, `.h` | no | Passes the names hint to whisper.cpp as its initial prompt. |
| `app/Sources/AuraUI/HOLTerminalView.swift` | no | The HOL mic shows “in use by the chat” instead of a stop button that did nothing. Changes HOL behavior. |
| `app/Tests/AuraKitTests/WhisperTests.swift` | no | Tests for the names hint. |
| `app/Tests/AuraKitTests/RecoveryTests.swift` | no | A reconnect restore ends the dictation context (Aura's round-1 ruling). |

The two HOL-visible changes (the shared engine filters, the HOL mic indicator) need Aura's explicit approval. No server, spoken reply or Wisdom code changed.
