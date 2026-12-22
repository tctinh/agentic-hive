# Hive incidents

Concrete evidence behind changes to Hive physics (SPEC §2.6, §21).

## 2026-09-30 — members start new work without announcing it

Crew: claude-opus-game, claude-opus-game-2 on debter (Claude Code).

Observed (Room generation 1–5, member transcripts):
- Both members announced their first task and later shared incidental findings
  (git sync state).
- New Beekeeper prompts ("check the Blacksmith work", "a new sync, check
  again") went straight to reading and `git` with no Room line. One member
  found a shared-code bug ("Crop care slot can never fill in a new run") and
  kept it in its own context.

Cause: the member instruction explained what the Room is but not when to use
it, and ended with "Keep coordination cheap", which reads as "stay quiet".

Change:
- member-instruction.md names three moments to post (starting, finding,
  done/blocked) and what not to post.
- hive-hook adds a one-line reminder on UserPromptSubmit only when the member
  has not posted for HIVE_QUIET_MINUTES (default 20; 0 disables).

Watch for: chatter volume rising, reminders ignored, or reminders prompting
low-value posts. Revert or tune if so.

## 2026-10-05 — WebUI mention delivery cannot allocate temporary files

Observed: Send reported `mktemp: failed to create directory via template
‘/tmp/tmp.XXXXXXXXXX’: Read-only file system`. The running dashboard unit had
`ProtectSystem=strict` and writable paths for `/srv/hive` and `/home/hive`,
but omitted `/tmp`. A mention post had already been recorded before delivery
allocated its temporary result directory, so a retry could duplicate it.

Change: allow the service to write shared `/tmp`, retaining access to existing
tmux sockets. Allocate delivery scratch before appending the Room post. A
focused regression test verifies that an unavailable temporary directory leaves
Room history and generation unchanged and sends no prompts.

## 2026-10-05 — accepted prompt reported as unconfirmed

Observed: a WebUI post to `sol-3` at 03:38:54 reported unconfirmed delivery.
The member received and answered it; its matching UserPromptSubmit receipt was
written at 03:39:14, after the roughly eleven-second confirmation window.
The informational `already running (idle)` line obscured that timeout.

Change: allow roughly 45 seconds for submission receipts, including queued
input on busy harnesses, and give WebUI subprocesses enough time for delivery
batches. Working and idle members still share the same paste/submit path;
stopped members launch with the prompt. Send results omit the running-state
line. Confirmation still requires the matching hook receipt and never repastes.
An isolated real Codex check queued a second prompt during a running tool and
confirmed its submission 31 seconds later. A delayed-receipt regression also
checks that accepted input gets one paste and one Enter.

## 2026-10-05 — waiting for processing makes accepted mentions look failed

Observed again after extending the receipt window: `sol-3` displayed the
Beekeeper's reply to Room #2706 in its transcript while Send reported unconfirmed
delivery. A busy Codex can accept input into its own queue before running the
prompt hook, so a longer receipt timeout delays the WebUI without establishing
that delivery failed.

Change: return on a matching hook receipt or two consecutive composer resets
after Hive's guarded Enter, with the harness still alive. A queued prompt is
accepted input, not evidence of processing or completed work. Live confirmation
that remains uncertain returns exit 2 and a separate `unconfirmed` report;
definite delivery errors remain failures. Retry Enter only while the submitted
text stays in the composer, never repaste it, and leave dialogs untouched.

Evidence: an isolated real Codex accepted idle input in 2621ms and busy input in
2858ms while its hook receipt remained unchanged, then answered the queued prompt
once. Regression checks cover swallowed Enter, an unchanged composer, missing
receipts, dialogs, and concurrent submissions. Production member sessions were
not changed.

## 2026-10-05 — packaged Room posting cannot find Python

Observed after activating member names and teams: WebUI Send failed at
`python3: command not found` in the packaged `hive` command. Python was a build
input and the WebUI's patched interpreter, but was absent from the shell
commands' runtime PATH. Checks inherited the host PATH and missed the omission.

Change: include Python in the package wrappers. Every package build now checks
joining, renaming, team mentions, posting, Room rendering, hooks, member status,
and the WebUI snapshot with an empty host PATH and an isolated Hive root. This
check reproduces the failure against the previous package and passes with the
fix.

## 2026-10-05 — multiline input is pasted but never submitted

Observed in an isolated real Codex session: a two-line message remained in the
editable input and delivery timed out without sending Enter. The submission
guard compared 32 characters from the message against the first visible input
line. A newline or a narrow terminal can end that line before 32 characters.

Change: compare the visible line as a literal prefix of the submitted message.
Keep the cursor-based composer check, dialog protection, matching hook receipt,
and accepted-input detection. Do not repaste or send Enter into transcript text.

Evidence: regression tests reproduce the old failure and verify one paste and
one Enter for multiline and narrow input. The real Codex session submitted and
answered multiline, long wrapped, and 28-column messages with the fix, including
input queued during a running turn. Production member sessions were unchanged.

## 2026-10-14 — blank composer rows strand pasted Codex input

Observed: the installed sender captured trimmed blank continuation rows and
rejected them before finding the active prompt. An isolated reproduction of its
exact functions pasted once, sent zero Enters, and produced no prompt receipt.
Room #9169 separately records four real members with the same trailing-blank
failure on October 12. Current live pane inspection was permission-blocked.

Change: read the full contiguous composer only for a journaled paste; blank
rows cannot license a search across dialogs or unrelated output. Match every
visible input row, refuse occupied drafts before paste, and retain hash/session/
pane/stage across interruptions. Retrying an owned draft submits it without
repasting. Accepted input stays pending until a new matching UserPromptSubmit
receipt. Explicit no-input failures can queue again. Stop triggers one bounded
deferred drain to cover a request arriving after the final tool checkpoint;
legacy attempted batches without the journal are not automatically retried.

Evidence: synthetic sender tests cover the original one-paste/zero-Enter case
now reaching one paste/one Enter/one acknowledgment, occupied/edited drafts,
blank/wrapped/narrow rows, dialogs, copy mode, delayed/stale ACK, duplicate IDs,
interrupted paste/Enter, session/pane changes and working-state races. Queue
tests include an actual Stop hook over an isolated root with a fake transport.
These checks do not establish live rollout or recovery of existing drafts.

## 2026-10-14 — an indented status footer is read as pasted input

The rebuilt sender still retained one release request at its pasted stage.
Its exact terminal layout was unavailable, so the actual cause remains
unverified. An isolated reproduction using an indented context-status footer
showed a separate parser defect: walking below the cursor included that footer
as input, causing the complete owned-message comparison to fail.

The parser now recognizes a narrowly formatted, blank-separated status footer
at the terminal's bottom edge. It excludes that row only after all preceding
input matches the complete expected draft, or is a known placeholder or paste
marker. Other text below the cursor remains input; partial or mismatched drafts
cannot use the footer boundary to pass. Request acknowledgment and the existing
paste journal are unchanged.

Synthetic regression controls cover one paste and one Enter with a matching
acknowledgment, blank and multiline drafts, a footer-like line inside the body,
unknown additional text, interrupted retries without repasting, and delayed
acknowledgment. No live request was submitted or recovered by these tests.

The installed queue also prevented a later mention from reaching that owned
draft: `attempted=true` suppressed all automatic retries until another Stop.
Read-only state showed four idle recipients of Room #11177 retaining the same
batch at `pasted` without a new acknowledgment. A new mention now permits one
guarded attempt when the batch's full hash, IDs and session match its journal.
Legacy, mismatched and busy cases remain queued. An integrated fake-terminal
test interrupts the first paste, adds a second request, and verifies one total
paste and one Enter for the first batch with the second request retained.

## 2026-10-15 — resumed members wait at directory selection; old journals block new input

Read-only capture showed Sol6 at Codex's `Working directory · resume` selector:
its recorded conversation directory was `/srv/hive/projects`, while the member's
configured workdir was `/srv/hive/projects/debter`. Wake passed the conversation
ID without an explicit directory. It now passes `resume ID --cd WORKDIR`, using
the existing configured/launch-directory selection. Codex 0.159.3's
[resume resolver](https://github.com/openai/codex/blob/rust-v0.159.3/codex-rs/tui/src/session_resume.rs)
uses an explicit cwd override without prompting. The parser also rejects this
selector, whose selected row uses the same arrow as a composer.

Captured Codex layouts had a model/path/task footer followed by shortcut and
warning text, with no context-percentage row. The earlier footer fixture did
not cover that layout. The sender now recognizes that separated native footer
block, still requiring the complete expected draft before excluding it.

Legacy journals were a separate live blocker. Bounded read-only searches found
the full old Astra and Sol6 prompt hashes and IDs in persisted user messages in
their exact Codex sessions. Their newer single-slot hook receipts had displaced
that evidence. On an unconfirmed journal, the sender can recover this exact
native evidence from the member's cached transcript, within its Codex home;
developer/tool/compacted text, another session and partial matches cannot confirm
input. Missing history leaves the outcome unconfirmed.

Worker1's old IDs had already been handed off through hooks, without a matching
terminal prompt receipt. That does not prove terminal submission. For a
different batch in the same session, explicit per-request handoff receipts and
a verified empty composer can retire the obsolete transport into
`retired-prompt-delivery.json`, without inventing an ACK or replaying it. An
occupied draft still blocks input. This handoff also lets a newer latched batch
reach the sender; a high Room cursor alone cannot release it.

Regression fixtures cover these layouts, configured-directory arguments,
historical exact-user evidence and rejection controls, hook retirement without
an ACK, occupied drafts, and the queue-to-sender recovery path. They do not prove
live delivery after deployment. A disposable native test could not create its
separate tmux socket in the sandbox; its escalation was aborted before launch.

## 2026-10-15 — a running resumed member loses Terminal and Restart controls

After the verified delivery build was activated, Astra's replacement Codex PID
was alive at a normal composer, while telemetry still described the ended
previous process. The API correctly reported activity as unknown, but the
dashboard equated unknown activity with no running process. It showed Wake
instead of Terminal/Restart; Wake found the already-running agent and appeared
to do nothing.

The snapshot now exposes process presence separately as `running`. Controls
use that fact, while the badge preserves unknown activity. No telemetry is
rewritten and no idle/working turn is inferred. The third tab names both
offline and unknown cases. Wake/restart polling also recognizes a running
process without waiting for a new turn hook.

Live owner Room request #11413 received a matching UserPromptSubmit receipt
and Astra's linked reply #11414 after activation of b734e1f. That establishes
real mention submission and response; it is separate from the controls fix.
API and actual-render regressions cover a new live PID with ended telemetry,
stopped sessions and compatibility with older snapshots.

Read-only follow-up showed Sol6's newer attempted batch differed from its old
journal, whose exact persisted user-turn evidence was valid. The dispatcher
latched before the sender could examine that evidence. It now also allows a
guarded sender call for a same-session journal with a matching submission
receipt/proof or exact native-history proof. It does not mutate that evidence
or submit input itself; busy members and unproven legacy attempts stay queued.
An integrated fixture verifies that quoted developer text cannot release this
latch, then that the real old user turn permits exactly one new paste/Enter.

## 2026-12-22 — a stopped Codex member cannot be woken

Observed: `astra63` was woken at 13:34 and Codex exited at once with `Error: Cannot
confirm --add-dir in the current workspace before resuming.` The pane fell back to a
shell, `hive-member status` said dead, and six messages waited. The test suite passed: its
stand-in Codex accepts any option.

Cause: `hive-launch` gave `--add-dir $HIVE_ROOT` on every start. Codex 0.179.0 (installed
18 December) checks that folder against the saved conversation before resuming one, and
ended every resume we tried, with or without `--approve-for-me`.

Change: a resume names the folder as `sandbox_workspace_write.writable_roots` instead. A new
conversation still uses `--add-dir`. Only leaving the option out is not enough: the member
then starts without write access to the Hive.

Evidence: real Codex 0.179.0 with its own home and no model behind it. The old launcher
reproduces the error; the new one resumes, and the turn it records has the same sandbox as
a new conversation. `test/session.sh` checks the options. No live member was woken.
