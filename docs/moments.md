# Reviewing Moments locally

In the Mac chat panel, open **… → Moments**. Use **New** to describe an Awe-ha or a
breakthrough yourself. **Review** shows temporary suggestions. Acknowledge a change in
understanding only if it matches your experience. By default, **Save and publish to Vault** is a separate
decision for either kind of Moment. **Saved** shows approved records and lets you delete them.

## Recognition and privacy

**Permanent retention** starts off, including when upgrading an existing library. Turn it on to
save newly verified breakthroughs and Awe-ha Moments you acknowledge in the Mac app. This includes
publishing compressed Vault copies. Switching it on leaves earlier suggestions alone. Switching
it off stops automatic saves and keeps existing records until you delete them. You can still
save individual Moments manually. An unconfirmed suggestion or an unverified report never triggers
an automatic save.

Recognition, voice analysis and personalization also start off. In **Privacy**, enable suggestions for chat and plan checks first.
You can then independently enable local dictation analysis and personal expression baselines.
Aura keeps those choices for this Vault in `moments/preferences.json` in its data directory.
Changing recognition, voice or personalization clears automatic suggestions, unfinished predictions and baselines.
Manual drafts remain available until they expire. Turning recognition off also turns off both enhancements.

- Completed Mac chat turns of up to 1,000 characters can suggest an Awe-ha. The English rules
  look for explicit understanding, reversals of assumptions and reframing combined with other cues.
  Review the actual text before saving. Enthusiasm alone cannot confirm an experience.
- Optional baselines keep at most 24 observations per input mode and discussion context in memory.
  Use **Clear baselines and suggestions** to reset them. Restarting the server clears them too.
- Voice processing works on standalone dictation. The analyzer uses Whisper's existing bounded
  samples and runs in the background. Moments writes no audio file. It estimates internal pauses,
  pitch variation, energy range, words per second and filler proportion. Only available measurements
  for an unedited take accompany the submitted text as separate local metadata. The composer drops
  them on a device or conversation change, after 90 seconds or when sent. Sending never waits for
  analysis. The thresholds are experimental. Synthetic tests do not establish real-world accuracy.
- Automatic suggestions stay in memory for up to 15 minutes of review. Open **Review** or refresh
  to inspect them.

## Terminal and storage

Restart Aura after installation and close older Vault-mounted sessions. Existing container
mounts do not pick up new exclusions. Use a private terminal because review text may remain in scrollback.
The optional `initialize` command lays out both folders and the index without sample entries.
From the project root, run one of these commands.

```sh
uv run python -m aura.moments initialize
uv run python -m aura.moments awe-ha
uv run python -m aura.moments breakthrough
uv run python -m aura.moments list
uv run python -m aura.moments delete
```

Describe the earlier understanding or obstacle and what changed. Each answer takes one line of up to
1,000 characters. Avoid secrets. For an Awe-ha, type `yes` to acknowledge the experience. For either kind,
type `save` to approve both retention and a compressed Vault copy. The terminal always asks. Other answers discard the draft.
A user-reported breakthrough remains **inconclusive**. Saving it makes no claim about what a test proved.

Drafts stay in the review process. Decisions expire after 15 minutes, checked on the next operation.
Approved records live in `moments/state.json.gz` under Aura's data directory. The Vault receives copies in
`The_Witness_Relational/Moments/` as `.md.gz` notes and a `Moments_Index.md.gz`. The Map links to that index.
Aura reads the records directly. To read a Vault note without creating a second file, use
`gzip -dc "path/to/note.md.gz"`. Gzip is lossless. Anyone with filesystem access can decompress it.

The first library read migrates the previous JSON and generated Markdown files. Aura checks existing
files before replacing them, verifies the compressed state, and preserves local edits on conflict.
The small preferences file contains switches and a Vault path. Drafts, baseline samples, and audio
are never written to the library.

Use `delete` with the full ID and confirm the deletion. The record and generated note disappear.
An opaque deleted ID remains to reject replay. Deletion cannot recall external copies or backups.
Editing or deleting a generated note by hand does not change the private record.
Run `list` to recover missing notes or the index after an interruption. If a copy has local edits,
preserve those edits elsewhere and move the conflicting file out of the generated folder before retrying.
The review log records the decision without the note text. Saving does not change prompts, Resolution,
Knowledge, Wisdom, or the Witness Log.

## What the source audit established

The Mac app's bundle and running executable point to the development checkout at
`~/code/Aura`. The source reviewed here started at `cbe027c`. The executable path alone cannot prove
which Python revision is loaded. The older Vault checkout at `ae294c9` and the separate
`AgencyReview-c07ae8b` directory are distinct from that development checkout.
The live Vault has both Chats and Resolution.

- [Vault map](../src/aura/tools/vault_map.py) already assigns shifts in perspective to the relational layer.
  The existing Witness Log reserves entries for consequential decisions.
- [Private places](../src/aura/private_places.py) and [Onion flow](../src/aura/onion_flow.py)
  exist in the development checkout. Naming a chat or plan can affect access. Naming Moments grants none.
  Onion's topic counts do not establish a change in understanding.
- [Plans](../src/aura/plans.py) checks regressions and replanning. Counts and the latest criterion
  results cannot reconstruct a prior prediction. [Path checks](../src/aura/path_checks.py) establish
  only their own conditions. A completed Create review supplies no independent technical result.
- [Resolution](../src/aura/resolution.py) keeps its approved entries in the data directory.
  The Vault receives copies. [Transcripts](../src/aura/transcripts.py) preserve compacted history,
  and [Synthesis](../src/aura/synthesis.py) holds evidence. Moments reads neither.
- [Whisper input](../app/Sources/AuraKit/WhisperInput.swift) bounds dictation at 120 seconds of
  16 kHz samples. No acoustic thresholds or recognition accuracy have been established.

## Evidence boundary

The [live plan observer](../src/aura/moments/breakthrough.py) watches committed plan revisions.
A replan must replace a tool after a documented failure, retain the same check and record a ruling.
The observer records the expected passing check before the replacement runs. It accepts a fresh
tool result only when that check and all goal criteria pass. A routine success, a tool status,
a judged result or a higher progress count cannot establish a breakthrough. The observer skips
plans marked private and drops unfinished predictions after 15 minutes.

Verification covers the recorded checks. The explanation for the improvement remains a hypothesis.
The memory-routing example was illustrative. Saving does not create links across conversations
or promote lessons to other memory systems.

Run `uv run pytest -q tests/test_moments.py` and `swift test --package-path app --filter MomentsTests`
to check the review flow, persistence, plan observer and synthetic audio.
