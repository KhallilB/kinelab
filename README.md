# Kinelab

Use Kinelab to check a motion comparison in your existing chat or at the
terminal. Ask what changed, where to check it and how many independent
recordings support it. Kinelab checks the selected evidence locally.
Your chat client decides how to present the answer.

For example, if a foot slides during a stop, first check that both runs
include the stop. Inspect the same sample in both versions before blaming
the model. A difference alone cannot tell you what caused it.

## What you can do today

- [Investigate one stop](#follow-one-stop-from-chat-to-the-source). Check a changed
  reading, its source and the number of independent recordings in one chat.
- [Keep asking about that stop](examples/one_chat.md). Check a character
  draft, a separate model study and a shared reason on one connection.
- [Ask about a stop in chat](#ask-about-a-stop-in-chat). Follow the current
  question to its verified coverage without copying files between tools.
- [Preview a project](examples/workspaces/). See which reviews it lists,
  such as heel contact or the point where an animation loops.
- [Check test coverage](examples/locomotion-demo/). Compare each run with
  the plan. See how many intervals are missing or extra and whether the
  recorded test group, dataset or scoring tool changed.
- [Compare saved runs](#compare-saved-runs). Check two receipts and their
  files before sharing coverage counts.
- **Use a script or AI agent.** Add `--json` to `kinelab workspace` or
  `kinelab preflight` to get the same results in a format tools can read.

## Follow one stop from chat to the source

Ask “What changed at this stop?” Then ask “Can I check the original?
How many independent recordings support that?” This synthetic example
uses one read-only MCP connection. It needs no file access from the client.

From the checkout with Python 3.12 or 3.13, preview the evidence first.

```sh
uv sync --locked --extra mcp
.venv/bin/python examples/investigate.py --answer
```

The offline answer omits the session reference. Use `--json` instead of
`--answer` to see each underlying check.

Start this temporary stdio server from the same checkout. Use absolute
paths if your client doesn’t expand shell variables.

```sh
"$PWD/.venv/bin/python" "$PWD/examples/investigate.py" --serve
```

Ask “What changed at this stop, and where can I check it?” The client
can call `answer_review` with no arguments. A ready answer includes both
values, their difference, the preferred direction, a source frame, the
recording count and the limits of the evidence. If unavailable, stop and
check the selected review. Never reuse numbers from an earlier turn.

Ask “What happens one frame later?” The client passes `turn_ref` and
`follow_up.event_ref` to `inspect_neighbors` on the same connection.
You can also check the individual sources with `get_review`, `cite_moment`,
`inspect_check` and `inspect_support`. The last two take `arrival` as
`check_id` in this example. These reads leave the selection and files
unchanged. They cannot record a decision or start a job.

A host can offer this combined read with `AnswerInvestigation`. Supply a
single revision for the inputs and all permissions. Advance it atomically
on every change, including withdrawal and regrant. Return `None` during
updates. If your host cannot provide that guarantee, use the individual
checks. The fixed revision in this example is for its static fixture only.

At sample 8 on recording-a, the arrival reading fell from 180 s to 120 s.
The change is −60 s. This example prefers a higher value. The sample time
is 4/3 s. Three paired windows come from two independent recordings.
These readings alone cannot tell you the cause.

The first answer also checks the following frame. At sample 9 the
recording clock reads 3/2 s. The full export has arrival readings of
150 s for the baseline and 210 s for the candidate. The short export
omits both readings. A missing reading is unknown only in that export.
The peak happens to fall on sample 9 for this candidate. For other
recordings use `next_sample` for the next reading and `cite_moment`
for the peak.

Ask “Is the evidence still current?” The question can be ready while the
files have changed. Check `evidence.status` before quoting a result.
Verification here covers the comparison files and declared intervals.
Each measurement needs its own check.

Ask “What can I still check?” If an export changed or went missing,
the first reply explains how to restore it. Try `--stale --answer` or
`--missing --answer` for the same advice offline. Both exit with code 1.

Try `--without-frames --serve` to practice when the frames are unavailable.
The first reply offers the timing check. Pass its `turn_ref` and
`follow_up.check_id` to `inspect_check`. Stay on the same connection.
Use `--without-frames --answer` to preview the advice offline.
Hosts can set the loader to `kinelab.answer.missing_frames` only when
the source is authorized and the provider is missing. If access changes,
stop and check the selected review again.

Try `--stale --serve` for a changed file or `--missing --serve` for a
missing one. Restart without that flag to restore the original example.
Use a new turn. To ask about a different project in the same chat,
[try the two-clock loop](examples/trial-client.md#continue-after-checking-the-replay)
in a fresh connection. Your chat host must support changing connections.

To check the answer without chat, run these commands from the checkout.

```sh
.venv/bin/python examples/investigate.py
.venv/bin/python examples/investigate.py --return
.venv/bin/python examples/investigate.py --sheet stop.html
```

For Kinelab styling, use the [optional styles](CONTRIBUTING.md#optional-browser-styles).
The first command leaves sample 9 selected. The second requests sample 8.
Open the optional sheet and press Tab then Enter to step to sample 9.
Press Tab twice then Enter to return. Use a new filename for each sheet.

To record your own choice, set the example path from the checkout.
Run the save in a new trusted directory. Only use the example reason
if it matches your judgment.

```sh
python="$PWD/.venv/bin/python"
example="$PWD/examples/investigate.py"
cd "$(mktemp -d)" || exit 1
ref=$("$python" "$example" --save inconclusive --reason 'Review is incomplete.')
"$python" "$example" --reopen "$ref"
```

Keep the directory and reference together to reopen this record.
Closing chat doesn’t delete the record or the sheet. The separate
scorecard and unlinked replay cannot verify this timing comparison.

To [resume this decision in a fresh chat](examples/trial-client.md#resume-a-shared-decision-in-a-fresh-chat),
share it from the same directory. Keep the reference in the host settings.

```sh
"$python" "$example" --share "$ref"
"$python" "$example" --serve --decision "$ref"
```

Use the second line as the temporary client command with the values expanded.
Ask “Why did the reviewer stop?” Then ask “What happened at the next frame?”
The client can call `get_decision` and `answer_review` without arguments.
To stop sharing, run `"$python" "$example" --revoke "$ref"` in the same
directory. This stops future reads. Earlier replies may remain in the chat.

### Check the positions without a viewer

From the checkout, run `.venv/bin/python examples/replay.py`. At sample
8 the recorded ball positions are one metre apart. Pass the `selection`
value for sample 9 as the only argument to reopen that frame in a fresh
process. The `illustration` and `hand` fields describe an invented rig
example. The recording supplies only runner and ball positions.

For a live review, pass the current connection, approved investigation,
turn and citation to `kinelab.replay_view.replay`. Check access on every
open. A saved selection alone grants no access.

### See the positions behind the answer

Use the optional replay when you need to compare positions. It starts
paused at the same synthetic contact as the chat example. The ball is
one metre farther along in the candidate at sample 8. This distance
cannot explain the timing change.

From the checkout with the Python environment above, run these commands.

```sh
npm --prefix studio ci --ignore-scripts
(
  cd studio &&
  node_modules/.bin/vite build replay &&
  ../.venv/bin/python ../examples/replay.py --build &&
  ../.venv/bin/python -m http.server 4189 --bind 127.0.0.1 --directory replay/dist
)
```

Open [the paired view](http://127.0.0.1:4189/). Use **Next** or
**Previous** to step both versions. **Contact · 8** returns to the
citation. **Exchange example** shows an illustrative rig. The recording
has only the runner and ball positions. Press Ctrl+C to stop the server.

To check the frame in the terminal, pass the part after `#` in the link
to the text example above. If the link fails, reopen the citation and
rebuild the page.
Anyone on this computer can read the static example while it is served.
Keep it separate from rating sessions. For live data a host must check
access again on every open.

### Try a character change at the cited stop

In the paired view, choose **Try a character change**. Check **Lean
forward** and step back once. At sample 7 the head positions differ by 0.148 m. Choose
**Contact · 8** to see posture held at the reach. **Wider silhouette**
changes the blue torso without moving joint centers. The grid under the
courier marks the recorded body position.

Use **Between samples** and **Save draft** to download the settings at
5/4 s. Try **Open draft** after a reload, or use the terminal command
below with the downloaded file. The static example recognizes the unchanged
files for these four times and two switches. Use the terminal for other
times. **Return to recording** keeps the draft in this tab until reload.

Keep the original recording. Try a different lean on a synthetic courier
attached to the runner. The joints come from a demonstration rig. The
recording supplies the runner and ball positions. The rig cannot show
whether the real motion improved.

```sh
draft="$(mktemp -d)/courier.json"
.venv/bin/python examples/character_draft.py --lean 1 --seconds 5/4 --save "$draft"
.venv/bin/python examples/character_draft.py --open "$draft" --step 1 --width 1
.venv/bin/python examples/character_draft.py --open "$draft" --reset
```

At 5/4 s there is no measured pose. Step to sample 8 to see why the reach
holds posture while the silhouette can change. Compare travel on the way
in and out. The last two commands preview changes. Use a new filename
with `--save` to keep one.

The host passes its approved citation and current review to
`inspect_draft`. It supplies the trusted rig and evaluator and updates the
revision when any input changes. Keep the draft local. If the recording
or profile changes, reopen the current citation and start a new draft.

### Ask about a draft in chat

Use the synthetic draft you just saved. Review the settings and timing
first. Start the temporary server with that file and its approved digest.
Keep both in the host command, outside the conversation.

```sh
digest=$(shasum -a 256 "$draft" | cut -d ' ' -f1)
"$PWD/.venv/bin/python" "$PWD/examples/investigate.py" --serve --draft "$draft" "$digest"
```

Ask “What changed when I leaned forward?” Then ask “What happened at the
reach? Did the head stop moving?” Keep the viewer closed. At sample 8
the head positions match, but the head traveled 1 m in the original and
about 1.011 m in the draft since sample 7. At the first sample, travel
from the previous sample is unknown. No measured pose exists at 5/4 s.

The client calls `answer_review`, then `inspect_character` with the same
`turn_ref`. For a closer look it adds the returned `draft_ref` and one
listed `sample`. Ask about sample 7 to check the 0.148 m gap. These reads
cannot move the viewer, change settings or approve a version.

If the tool disappears, check the file and citation before starting a new
connection. Use a trusted local directory. Replacing the file ends this
approval even if you put the old bytes back. A live host must advance its
permission revision on each change, including reapproval.

To see the movement, open the original draft in the paired view. Step to
the suggested sample. A host with the current `CharacterReview` can also
call `reopen(detail)` after you choose a frame. It rechecks the full reply
and returns draft text for **Open draft**. A stale reply leaves your file
untouched. A new session needs a fresh reply.

### Ask for a smaller or larger movement

Use the same approved draft and a single chat. The host adds
`--variations` to allow a small comparison. Leave it off to inspect
only the current draft. With the synthetic lean example, ask “Which
allowed change reduces travel at the reach?” Then ask “How far does
the head move into that pose in each version?”

```sh
"$PWD/.venv/bin/python" "$PWD/examples/investigate.py" --serve   --draft "$draft" "$digest" --variations
```

The client uses the turn and draft references from `inspect_character`
with `propose_variations`. Choose `less_travel` or `more_travel`. The
two options change one setting each. Pass the selected `proposal_ref`
with the same turn and draft to `inspect_proposal`. A repeat uses the
existing result. You can still ask about the original stop.

The ranking adds distances for protected joints going into and out of
the reach. A smaller total says nothing about contact or perceived
quality. Inspect the individual distances and ticks. Only you can
change the draft. If the file changes, approve the new version and
start a fresh connection.

To check the same result without a viewer, use a new directory. Run
these commands in the checkout with the same draft path and digest.

```sh
out=$(mktemp -d)
.venv/bin/python examples/investigate.py --draft "$draft" "$digest"   --propose less_travel > "$out/result.json"
.venv/bin/python -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["request"]))'   < "$out/result.json" > "$out/request.json"
.venv/bin/python examples/investigate.py --draft "$draft" "$digest"   --replay-proposals "$out/request.json" > "$out/again.json"
cmp "$out/result.json" "$out/again.json"
```

### Keep a version for another session

[Ask about a kept version in a fresh chat](examples/one_chat.md#resume-from-a-kept-version)
without sharing your reason. To check the decision offline, use the
steps below.

You can record a decision about the head movement into the reach.
Start with an absolute path to the approved synthetic draft. Use a
trusted private folder and keep the latest receipt separately.

```sh
py="$PWD/.venv/bin/python"
examples="$PWD/examples"
folder=$(mktemp -d)
cd "$folder"
"$py" "$examples/kept.py" --draft "$draft" "$digest" --preview
```

Check the original and draft distances at ticks 7 and 8. To keep
this example, give a one-line reason of up to 240 characters.

```sh
receipt=$(printf '%s\n' 'Compare this reach again.' | \
  "$py" "$examples/kept.py" --draft "$draft" "$digest" --choose Keep --after new)
"$py" "$examples/kept.py" --draft "$draft" "$digest" --show "$receipt"
```

The folder holds the decision and reason in plain text. To change
the decision, repeat the save with `--after "$receipt"` and choose
`Revise`, `Discard` or `Keep`. Save the new receipt. The earlier
records stay on disk. A stale receipt stops the next write. If
reopening fails, restore the complete folder and the original draft
before retrying. A receipt alone cannot recover missing records.

## Ask about a stop in chat

Try the two calls locally from the checkout with Python 3.12 or 3.13 and uv.
The example uses the official MCP client. It needs no model or saved client settings.

```sh
uv run --locked --extra mcp python examples/ask_review.py
```

At frame 8, the baseline covers the one planned interval. The candidate
missed one and added another. Restore the planned stop before comparing
motion. A coverage check alone cannot tell you why the foot slid.

To try this with a chat client that supports temporary stdio servers,
run `uv sync --locked --extra mcp` and use this command from the checkout.

```sh
"$PWD/.venv/bin/python" -m kinelab.review_mcp --launch "$PWD/examples/verified-run/inspect.toml"
```

Ask “Was the stop included?” Then ask “What did each run miss, and what
should I check next?” The client should call `get_review`, then
`inspect_check` with that session’s `turn_ref` and `check_id` set to
`coverage`. Read the comparison status in `summary`. A completed check
can report a blocked comparison. Stop the server to end the session.

Only the host chooses the launch file. Use trusted files on stable local
storage. The new `review-launch-v2` example binds the selected revision to
a catalog and alias under `reviews.evidence.coverage`. The original
`review-launch-v1` still supports discovery. A listed check describes
the review. Confirm the tool is available before calling it.

If the check is unavailable, confirm access and reconnect using the
approved launch file. For a changed input, restore the approved bytes or
request a new review. Never reuse a reference across connections.

### Find the first violation

Ask “Where did drift first exceed the limit?” Then ask “What happened
next?” This example adds synthetic diagnostics to the approved stop.
These readings cannot fill a gap in the candidate export.

```sh
uv run --locked python examples/review_incidents.py
```

Enter each command on its own line. Use `first` to find tick 8. Drift rose
from 1 to 3 mm against a 2 mm maximum. Use `next` to reach tick 10.
The reading is 5 mm. The previous value is unknown because frame 9 is
missing. Use `filter speed` to hide all three violations. No speed readings
are available. Use `clear` to return to tick 10. Only `seek` moves the
sample playback cursor. Use `quit` to exit. Add `--json` for structured output.

For a temporary chat session after syncing the MCP extra, run

```sh
"$PWD/.venv/bin/python" "$PWD/examples/review_incidents.py" --serve
```

Call `get_review`, then `review_incident` with the current `turn_ref` and
`direction` set to `first`. Include the returned `event_ref` for `next`
or `previous`. Use `current` and the same reference to check a `metric`
filter. Omit the filter to clear it. Check the total, gaps and measurement
support before interpreting a count. Chat cannot move playback.

### Compare the frames around contact

Start a temporary tools-only stdio session from the checkout.

```sh
uv run --locked --extra mcp python examples/inspect_neighbors.py --serve
```

Ask “Where is the first failure?” and then “How far did the object move
before and after it? Which frames have estimates?” Use `get_review`,
`review_incident` with direction `first`, then `inspect_neighbors` with
the same turn and event references. The candidate moves from 3 to 4 to
5 metres along the first axis. At sample 8 the force reaches 6 N against
a 5 N maximum. The object is one metre farther right than the baseline.
There is no estimate at contact.

For a visual check, save the same evidence to a new local file.
Open it from the checkout to use the [optional styles](CONTRIBUTING.md#optional-browser-styles).

```sh
uv run --locked python examples/inspect_neighbors.py --sheet contact.html
```

Press Tab twice and Enter to check the estimate at sample 8. Compare the
two layer indices with their planned frames. The candidate lacks a back
observation at sample 9. Add `--gap` and choose a new filename to see a
missing sample. A saved page remains readable after access changes.
Keep it in an approved location.

For the candidate alone, use `--record candidate.rrd` instead of
`--sheet contact.html` with the recording extra. Seek to displayed
sample 8 in Rerun. The text and chat checks work without the viewer.

### Follow a number back to both runs

Ask “Both values fell. Did both improve?” Then ask “Where did that
number come from?” Try the synthetic timing review in one session.

```sh
uv run --locked --extra mcp python examples/ask_review.py timing
uv run --locked --extra mcp python examples/ask_review.py missing
```

In the first session, both readings refer to the stop at source frame 8,
revision `timing-v1`. The scored interval starts there at 0 seconds.
Delay fell from 2 to 0 min. Lower is better for delay. Arrival fell
from 3 to 2 min. Higher is better for arrival. The candidate lost 1 min
on that measure. The readings cannot explain why.

In the second session the candidate arrival is missing. Its revision is
`timing-v1-missing`. Coverage is complete, but one measurement is absent.
The recorded zero for delay stays visible. Restore the missing reading
before interpreting either change. Compare the [local example](examples/decision.py)
with `uv run --locked python examples/decision.py missing`.

For a temporary chat connection, use this command after the local sync above.
Append `missing` for the incomplete case. Each launch prepares a temporary
copy of the synthetic comparison and removes it on normal exit.

```sh
"$PWD/.venv/bin/python" "$PWD/examples/review_measurements.py"
```

Discover the permitted checks. Call `get_review` once, then use its
`turn_ref` with `inspect_check` for `delay` and `arrival` separately.
Read the signed change as candidate minus baseline. Keep `sample` and
`unit` separate from `scored_offset_seconds`. Only these two measurements
are shared. The host binds one interval and one offset. A blocked
measurement returns an error with structured guidance and no direction.
Close the session on an unavailable check or a stale input.

### Count independent recordings in chat

Ask “How many recordings support that change?” Use the grouped timing
example for the whole conversation. Start one temporary stdio session.

```sh
"$PWD/.venv/bin/python" "$PWD/examples/review_support.py" --serve
```

1. Call `get_review` and keep its `turn_ref` for this session.
2. Call `inspect_check` for `coverage`, then for `arrival`. Arrival fell
   from 3 to 2 minutes at the selected stop. Higher is better here.
3. Call `inspect_support` with the same turn and `check_id` set to
   `arrival`. Three paired windows represent two independent recordings.
   Two windows came from the same recording.
4. Ask for a next check with `prepare_reply`. Verify the project’s
   recording assignments against the original trials before drawing a
   conclusion. A count alone cannot establish significance or cause.

For the terminal result, run `uv run --locked python examples/review_support.py`.
If access or either run changes, the count is unknown. Reopen with a
current approval for both runs. Never record an unknown count as zero.

### Check a suggested explanation

Ask “Did this change come from the recording?” A timing difference alone
cannot answer that question. Compare both exports with the original
recording at the cited frame.

```sh
uv run --locked --extra mcp python examples/ask_review.py follow-up
```

The client deliberately suggests a cause without evidence. It calls
`prepare_reply` with the current `turn_ref`, the `arrival` check and the
suggestion in `advice`. The server checks the files again. Compare `facts`
with the earlier reading, show `limitation` and `next_step`, and label
`untrusted_advice` as a suggestion. Treat it as plain text. It cannot
approve a change or start a job.

If the review changed, discard the answer. Reopen the approved comparison
and ask again with a fresh reference. The example saves no conversation.

### Resume a question in a new chat

Close the chat. In a fresh client, ask “What were we checking, which
frame was it, and what still needs a person?” The sample host keeps one
approved question about arrival. It creates a new turn each time.

Try the request in the terminal first. The history shows the question
and the exact check without measurements or actions. An edited question
previews a different request. It cannot change the approved one.

```sh
uv run --locked python examples/resume_review.py --history
uv run --locked python examples/resume_review.py --question "Was arrival later?"
uv run --locked python examples/resume_review.py --json
```

After syncing the MCP extra, start a temporary stdio connection twice.

```sh
"$PWD/.venv/bin/python" "$PWD/examples/resume_review.py" --serve
```

Call `get_review` in each chat. Compare the request ID in `brief`.
Use only the new `turn_ref` with `inspect_check` for `arrival`. Scoring
starts at frame 8 of the source, so the offset is zero seconds there.
Use `prepare_reply` to check a suggestion. The recording revision is
unknown. A person needs to inspect the original before assigning a cause.

Try `--case missing` to see what to restore. With `--case denied`,
`--case stale` or `--case unsupported`, stop and follow the recovery
step. The terminal checks the same permission. The example uses a fixed
synthetic request and saves no transcript.

### Ask why someone rejected a change

Prepare a synthetic decision in a fresh local directory. Start in the checkout.
Only the operator runs the save and share commands. The client should have
access to tools alone.

```sh
uv sync --locked --extra mcp
python="$PWD/.venv/bin/python"
demo="$PWD/examples/share_decision.py"
cd "$(mktemp -d)"
"$python" "$demo"
```

The draft shows a shorter delay, an earlier arrival and a changed required
event. A separate scorecard passed. The reported replay is unlinked and
the study is pending. The example blocks keeping this change. To try a
rejection, save it and share it for local reading.

```sh
ref=$("$python" "$demo" --save reject)
"$python" "$demo" --share "$ref"
"$python" "$demo" --read "$ref" --json
```

Run `"$python" "$demo" --serve "$ref"` in that directory as a temporary
stdio server. Ask “Why was the change rejected and what is still open?”
A new client can call `get_decision` with no arguments. The model cannot
save or share the note. The host must grant access to all cited evidence.

Close the client and run `"$python" "$demo" --revoke "$ref"` from the same
directory to stop further reads. Revoking access leaves the saved decision
and any copies in place. This example uses synthetic permissions and
reopens the same fixtures each time. No experiment runs.

### Check a later frame in chat

Ask “What did we measure here, and what do we know two frames later?”
The reviewer is now at frame 12. The original question concerned frame 8.
Compare the proposed frame with an explicit choice in the sample host.

```sh
uv run --locked python examples/return_moment.py
uv run --locked python examples/return_moment.py --accept
```

The first command leaves the selection at 12. The second opens frame 10.
Both cite the runner in draft `draft-a` with the path and pose layers.
At frame 8 the baseline is 180 seconds, or 3 minutes. That is 1.5 seconds
above this sample’s diagnostic limit. Frame 10 is one third of a second
into the recording. Its measurement is unknown.

After syncing the MCP extra, use this temporary stdio command.

```sh
"$PWD/.venv/bin/python" "$PWD/examples/return_moment.py" --serve
```

Call `get_review`, then `cite_moment` with this session’s `turn_ref`.
Only the host can accept the offer. A host can retain the pending request
in memory across clients. Restarting this example creates a new request.
If the recording changes, keep the current frame and reopen the request.

## Inspect the local installation

From a synced checkout, run `.venv/bin/python examples/diagnostics.py`
or add `--json`. Review versions, current directory access and the sample
runner’s executable flag locally. A missing optional package leaves
offline coverage checks available. An unknown version means the metadata
couldn’t be verified. These checks neither load providers nor test a job.
The report stays separate from chat. Inspect it before sharing.

## Try it

Start at the repository root with [uv](https://docs.astral.sh/uv/getting-started/installation/)
and Python 3.12 or 3.13. Preview the sample project's review topics.

```sh
uv run --locked kinelab workspace examples/workspaces/movement.toml
```

The preview lists **Heel contact**. It reads the project file without
opening an animation or running a test.

Now check a sample plan that lists a walk, a turn and a stop. The original
run (baseline) lists all three in a different order. Kinelab checks the
interval names, so order doesn't matter. The new run (candidate) leaves out the stop.

```sh
cd examples/locomotion-demo
uv run --locked kinelab preflight plan.toml baseline.toml partial.toml
```

Kinelab reports **Coverage blocked** and one missing interval in the candidate.
The command exits with code 1. Compare [the plan](examples/locomotion-demo/plan.toml) with
[the candidate](examples/locomotion-demo/partial.toml) to see which one.

Run the same check with the complete candidate.

```sh
uv run --locked kinelab preflight plan.toml baseline.toml candidate.toml
```

Kinelab reports **Coverage matched** and exits with code 0. Both runs list
all three intervals. Their test group, dataset hash and scoring tool hash
also match the plan.

The command compares the values in three TOML files. Verify the source
data and scoring tool before comparing scores.

## Save a reason for a character choice

Inspect the courier's hand across two short recordings in this separate
synthetic example. Each tick is 1/30 s. The first recording reverses
direction in the original and both variations. In the last recording,
only the turn variation reverses. A distance alone cannot tell you which
way the hand moved. Compare the three positions in centimeters.

```sh
choices=$(mktemp -d)
.venv/bin/python examples/character_choices.py "$choices" turn
.venv/bin/python examples/character_choices.py "$choices" turn --recording last --side exit --after empty --save Revise --note "Check the change of direction"
.venv/bin/python examples/character_choices.py "$choices" turn --history
```

Use `--after empty` only for a new history. Otherwise inspect `--history`
and use its last reference with `--after`. Keep, Revise and Discard
each append a local record. None change the character or delete a version. Use `--open` with the returned
reference instead of `--history` to check that choice and its two ticks.
If a reply is lost, check history before saving again. If another choice
arrived first, review it and decide whether your note still applies.

Use a trusted folder. The example uses one fixed reviewer. A host must
verify the reviewer, restrict access to the history and advance the
permission revision whenever the inputs or permissions change.

### Ask why a variation was rejected

Use a new folder and the synthetic hand comparison. Preview the measurements
before sharing. The example approves all three sets of positions in the last
recording for one session. Sharing the choice is optional.

```sh
choices=$(mktemp -d)
.venv/bin/python examples/character_choices.py "$choices" turn
.venv/bin/python examples/character_choices.py "$choices" turn --recording last --side exit --after empty --save Discard --note "The hand doubles back on the way out."
```

To share that choice, set `ref` to the returned reference in your terminal.
Run the first command below yourself. Give a temporary stdio client the second
command with the paths expanded.

```sh
.venv/bin/python examples/character_follow_up.py "$choices" turn last --share "$ref"
"$PWD/.venv/bin/python" "$PWD/examples/character_follow_up.py" "$choices" turn last --serve
```

Ask “Why did the reviewer reject this version? Does the original do it too?”
The client uses the current turn from `get_review` for
`inspect_character_choice` and `inspect_hand_measurements`.
Only the turn variation doubles back at ticks 20–22. That observation
cannot establish a cause. Chat cannot save a decision.

In another terminal, use the same folder to withdraw the note.

```sh
.venv/bin/python examples/character_follow_up.py "$choices" turn last --revoke
```

Ask what can still be verified. New reads can check the positions.
They cannot retrieve the choice or the note. A chat may retain earlier
answers. Start a fresh connection after sharing again.

### Reopen the exact hand movement

Use this optional offline page to compare motion and write a reason yourself.
From the checkout, use the same trusted `choices` directory. Open the
resulting file in your browser. Keep the page local because it includes
your saved notes, including ones you haven’t shared.

```sh
.venv/bin/python examples/character_note.py "$choices" > note.html
```

Choose **Inspect the last reversal**. Compare the two traces or read the
positions in centimeters. The bold segment shows the selected interval.
Under **Add a note**, choose **Keep**, **Revise** or **Discard** and
enter a reason. Change recordings and return to find your unfinished
note. Reloading the page clears unfinished notes.

**Download draft** requests a file. It leaves history unchanged. Check
the file, then replace `FILE` with its path and run these commands.

```sh
.venv/bin/python examples/character_note.py "$choices" --import-note FILE
.venv/bin/python examples/character_note.py "$choices" > note.html
```

Look for `saved` and a reference. Reload the page, open the entry under
**Saved reasons** and choose **Show saved pin**. Earlier decisions are
read-only. If you see `stale_decision`, keep the downloaded reason,
rebuild the page and review the newer choice before making a new one.
If you see `invalid_draft`, check the file and download the draft again.
Importing a note never grants chat access.

## Compare saved runs

From the repository root, try the trusted sample catalog on stable local
storage. It names both receipts and records the expected digest of each.

```sh
uv run --locked kinelab summary stop --catalog examples/verified-run/comparisons.toml
```

Both runs cover the planned stop. Inspect the movement separately to judge
quality. These synthetic records illustrate the checks without running a model.

Replace `stop` with `partial`. The candidate lists a turn instead of the
stop, so you get one missing interval and one extra. Check the candidate
against the original plan. Try `stale` to see what happens when a receipt
differs from the catalog. Recover the approved receipt before trying again.

Add `--json` for the decision, reason and next step. The summary omits
file paths and source IDs. A match exits with 0. A blocked or stale
comparison exits with 1. Missing, invalid or denied input exits with 2.

### Identify the runs behind the counts

Ask “Which two receipts did you check, and what did each run miss?”
Use this temporary MCP server after `uv sync --locked --extra mcp`.

```sh
"$PWD/.venv/bin/python" -m kinelab.review_mcp --launch "$PWD/examples/verified-run/runs.toml"
```

Call `get_review` and pass its `turn_ref` to `inspect_check` with
`check_id` set to `coverage`. The host opts in to sharing receipt digests
with `include_runs = true` under `reviews.evidence.coverage`. Each entry
in `runs` names the receipt by its SHA-256. It counts intervals against
the frozen plan. Leave the option off to keep receipt digests local.

You can repeat the check offline. Append `--json` for the same structured
result. The baseline covers one planned interval. The candidate misses
that interval and adds another. This example exits with code 1 because
the comparison is blocked. Check both receipts before interpreting a score.

```sh
uv run --locked python -m kinelab.tracking --launch examples/verified-run/runs.toml
```

If a file changes, restore the approved evidence. If access changes, ask
the host for a fresh review. Reconnect and repeat the check.

### Return to the same comparison

Ask “Which run missed the stop last time?” Keep the reference from the
approved comparison. A newer run can become the default while the old
revision remains available. No import or transcript is needed.

After `uv sync --locked --extra mcp`, try the synthetic comparison.

```sh
launch="$PWD/examples/verified-run/runs.toml"
python_bin="$PWD/.venv/bin/python"
ref=$("$python_bin" -m kinelab.reopen --launch "$launch" --save --json |
  "$python_bin" -c 'import json, sys; print(json.load(sys.stdin)["reference"])')
"$python_bin" -m kinelab.reopen --launch "$launch" --resume "$ref" --json
```

Save the reference with the host. The command leaves the receipts in
place and writes no session file. A successful open exits with 0. Check
`summary.status` for the actual coverage result. This candidate missed
the stop and added a turn, so the comparison is still blocked.

For a fresh chat, use this temporary stdio command.

```sh
"$python_bin" -m kinelab.reopen --launch "$launch" --resume "$ref" --serve
```

Call `get_review` and use the new turn with `inspect_check` for
`coverage`. The reference grants no access. If the evidence changed,
restore the original files. If permission expired, ask the host to
approve the comparison again.

### Try another export in the same chat

Ask “Would the next export fit this comparison?” Start the temporary
server below and use `get_review`, then `preview_repeat` with its
`turn_ref`. The host picks the new export. Chat can inspect the preview
but cannot save it.

```sh
.venv/bin/python examples/repeat_comparison.py --serve
```

Use `--json` instead of `--serve` to check the result locally. The new
export matches three samples. Add `--clock` to see the changed timebase
or `--missing` to see why one missing sample blocks the comparison.

To keep a separate compatibility snapshot, use `--save` in a trusted
directory and confirm once with `y`. A blocked preview needs no prompt.
The JSON links to the original comparison and leaves it intact. It
contains no new score. Each example starts a temporary project, so its
parent reference expires on exit. A persistent host must retain the
original project and approved mappings and provide stable reads.

### Ask a local MCP client for the same counts

The host chooses a trusted catalog and one comparison. From the repository
root, install the optional transport and check the same selection in the CLI.

```sh
uv sync --locked --extra mcp
.venv/bin/kinelab summary partial --catalog examples/verified-run/comparisons.toml --json
```

The sample exits with 1 because the candidate is missing one interval and
has one extra. If you have MCP Inspector, try a temporary stdio connection.

```sh
mcp-inspector --cli --method tools/call --tool-name comparison_summary -- \
  "$PWD/.venv/bin/python" -m kinelab.mcp \
  --catalog "$PWD/examples/verified-run/comparisons.toml" --alias partial
```

The only tool takes no arguments. It repeats the coverage check on each call.
The server reserves stdout for protocol messages. It offers no resources,
prompts or write actions. Reconnect after an initial refusal or a change to
the approved catalog or access. The core CLI works without the extra.

## Verify a saved result

From the repository root, check the [synthetic stop](examples/verified-run/).
The result records 3 mm of heel drift. The receipt lists the files for this run.
Use the expected digest below to detect changes to the receipt itself.

```sh
uv run --locked kinelab verify receipt.json \
  --registry examples/verified-run/projects.toml --project movement \
  --sha256 4a7daf69225c28533b679cd5e6a52560f60c9f86ee1c3d11d52d97e98bd96864 --json
```

Expect `verified` and exit 0. Leave out `--sha256` to check the files against
the receipt alone. Expect `self_consistent` and exit 1. Neither check proves
the measurement is accurate.

For your own project, use a registry you trust and keep the original digest
separate from the run. A replacement receipt can include new file hashes.
Don't use a digest supplied alongside a replacement to approve it.

## Verify an older receipt

On local POSIX storage, verify a `run-receipt-v1` with a trusted digest.
You can rebuild a disposable `receipt-view-v1` in a separate directory.
This example reopens the original after the temporary view is gone.

```sh
uv run --locked python - <<'END'
from pathlib import Path
from tempfile import TemporaryDirectory
from kinelab.compatibility import RecordPin

root = Path("examples/verified-run")
pin = RecordPin(
    project="movement", receipt="receipt.json",
    sha256="4a7daf69225c28533b679cd5e6a52560f60c9f86ee1c3d11d52d97e98bd96864",
)
with TemporaryDirectory() as folder:
    store = Path(folder)
    pin.rebuild(root, store)
    assert pin.verify(root, store=store) == pin.verify(root)
print(pin.verify(root).receipt.run_id)
END
```

Expect `stop-01`. Verification always reads the original run. If a rebuild
stops, omit the store or select the previous one. Retry in a new directory.
For an unknown receipt version, keep the file and use a compatible reader.
Check `CompatibilityError.next_step` for recovery instructions.

## Rebuild a cited figure

Check a synthetic figure against a shared decision and its scorecard.
This test rebuilds two points, 3.2 and 4.6 mm, and compares the SVG
byte for byte. It also changes a value and a unit separately.

```sh
uv run --locked pytest -q tests/test_figures.py
```

Use the `approved` fixture as a Python example. The host supplies an
independently approved `FigurePlan` digest, trusted plotting script,
active review, shared decision and receipt directory to `rebuild_figure`.
The script runs with your permissions. Temporary output does not sandbox it.
The example plotter supports one to three short labels on a 0–12 scale.

On `figure_mismatch`, inspect `differences` and keep the original figure.
Check the script, axes, units and rounding before trying again. Only
`figure_verified` returns SVG bytes. You decide whether to use them.
No report is edited. The figure cannot establish the research claim.

## Check a table value

The synthetic draft reports 4 mm of drift. Compare it with the saved result
before quoting it. Keep each proposed decimal as a string to preserve its
precision. Use a receipt digest from a separate trusted source.

```sh
uv run --locked python - <<'PY'
from pathlib import Path
from kinelab.citations import ClaimManifest, check_claims

draft = ClaimManifest.model_validate_json(Path("examples/claims.json").read_bytes())
result = check_claims(
    draft, Path("examples/verified-run"), approved_project="movement",
    receipt_sha256="4a7daf69225c28533b679cd5e6a52560f60c9f86ee1c3d11d52d97e98bd96864",
)
print(result)
PY
```

Expect `claim_mismatch` at `table.1`. The run recorded 3 mm. Review the
source, correct the draft and check again. Nothing was edited or published.
A match checks the quoted value. It cannot establish a cause.

## Choose a review question

[Ask about a stop in chat](#ask-about-a-stop-in-chat) to check whether
both runs included it. Offline, [compare the sample intervals](examples/locomotion-demo/#restore-a-missing-interval)
against the original plan.

### List questions for one role

Use the trusted sample launch file to see what a reviewer can ask.
From the checkout, run these commands and open `review.html`. Use
Tab and Enter to see the actions for each question.

```sh
uv run --locked python -m kinelab.context examples/verified-run/review.toml
uv run --locked python -m kinelab.context examples/verified-run/review.toml --html > review.html
```

The stop has incomplete coverage. The turn has no evidence yet. Opening
a row shows its ID, blocker and available action. Neither list opens
the evidence or grants access. Regenerate the page when access changes.
The HTML is a local snapshot. Keep it with the approved project.

Use `--status blocked` or `--status ready` to filter. For another page,
keep the filter and pass `--offset` and `--list-id` from the result.
If the list changes, start again without either option. Each page shows
at most 20 questions. Only the host should choose the launch file and
its registry, grants and display-safe labels.

### Ask about the same question over stdio

Use the same approved launch file as the [role preview](#list-questions-for-one-role).
Install the optional client support locally with `uv sync --locked --extra mcp`.
If you have MCP Inspector, try these temporary connections from the checkout.

```sh
mcp-inspector --cli --method tools/call --tool-name overview -- \
  "$PWD/.venv/bin/python" -m kinelab.review_mcp --launch "$PWD/examples/verified-run/review.toml"
mcp-inspector --cli --method tools/call --tool-name get_review -- \
  "$PWD/.venv/bin/python" -m kinelab.review_mcp --launch "$PWD/examples/verified-run/review.toml"
```

Compare the two question IDs and blockers with the page. The host chose
`stop`. Its evidence is incomplete at frame 8. Only coverage is listed.
This tells you which check is available. It cannot explain a motion defect.

To test discovery and removal without touching your client settings,
try the [temporary Inspector check](examples/trial-client.md).

Each command starts a fresh connection. In one session, `get_review`
keeps the same sample and revision even after a newer run. Reconnect
for a new review or changed grants. If access disappears, stop using
the old answer. The optional resource `kinelab://review/current` returns
the same selection. The `review_moment` prompt offers guidance only.
Treat question labels as data. This server cannot change files or access.

## Check which intervals support a summary

If you have only a rounded speed of 2.5 m/s, request the matching
measurements before comparing runs. Try the two synthetic splits.

```sh
uv run --locked pytest -q tests/test_result_bundle.py
```

In the [example](tests/test_result_bundle.py), the validation
intervals record 1.882 and 3.126 m/s. The test split reuses their names.
Mixing the files stops the check.

After approving the inputs, pass their bytes to `open_result_bundle`
with an independent `BundleBinding`. Pin the run, split, metric, unit,
revision, source digest, summary digest and planned interval IDs. The
reviewed JSON summary names its CSV companion by digest. Keep that binding
separate from the incoming files. Never infer it from a file name.

A missing companion returns `summary_only` with no rows. A `ready` result
identifies the observations you can check against the plan. It does not
recompute the score or decide whether the candidate improved.

## Preview two exports

To compare measurements without writing code, try the [two travel exports](examples/exports/README.md).

Run the synthetic cases from the checkout. They compare three stride
measurements recorded at different frame rates. Removing the same row
from both exports still stops the comparison.

```sh
uv run --locked pytest -q tests/test_compare_preview.py
```

Call `preview_comparison` with the host's independently approved project,
plan and full sample list. Use trusted dataset and evaluator declarations
for each export digest. These describe the source. The preview cannot
prove which evaluator ran.

Review each mapping, its units and exact sample times. If a row has the
wrong unit, correct that export and renew its approval. Keep the other
selection and retry. The preview saves nothing and does not score a run.

## Replay a column mapping

You can reuse a reviewed TOML profile when a source uses different column names,
units or timing. Save the profile and keep its approved SHA-256 separately.
Choose matching units or an explicit conversion from centimeters to meters.

```sh
uv run --locked kinelab preview-csv --policy examples/csv-preview/distance.json \
  --source measurements --split demo --profile examples/csv-preview/distance.toml \
  --profile-sha256 43062fb044cbc66b282a3c5a2c22dbb1c98305f4fe331859d5b72585b2f16c68 \
  < examples/csv-preview/distance.csv
```

The preview counts one row. In Python, `replay_mapping` preserves ID `001`
and returns 3/4 meter at 1/20 second. No converted file is saved.
If the columns or profile changed, keep the original and review the new mapping
before approving another digest.

## Correct a mapping in your browser

From the checkout, try the distance example in a trusted local folder.
The form uses the [optional KBUI styles](CONTRIBUTING.md#optional-browser-styles)
and Kinelab's stylesheet. It works without JavaScript.

```sh
mkdir -p .local/imports
uv run --locked python examples/import_sample.py --store .local/imports
```

Open the printed loopback address. Leave the unit blank and choose
**Preview import**. Follow the error link, choose **Centimetres (cm)**,
then preview again. Check the conversion and choose **Save import**.

The receipt stays in `.local/imports/.imports-study/`. A repeat confirmation
checks the existing receipt. If the save is uncertain, choose **Check saved
import**. If a file changed, get it approved and preview again.

This example accepts just the sample CSV and its approved mapping. Use it on
a trusted, single-user machine. The session holds the last saved selection.
Press Ctrl+C to stop the server. The receipt remains in the local folder.

### Reuse the profile for Parquet

Run the example from the checkout with the optional DuckDB reader.

```sh
uv run --locked --extra parquet python examples/compare_formats.py
```

Both encodings of clip 001 give 3/4 metre at 1/20 second. The example
creates its own synthetic file. A host must approve real inputs separately.
Pass the profile, ordered local file bytes and independently approved
digests to `kinelab.parquet.replay_parquet`. A missing or changed part
stops the whole import. Review the inventory before retrying.

Use text IDs, integer ticks and decimal or integer measurements. Text
fields use the CSV rules. Nulls follow the same checks as empty cells.
Convert absolute timestamps to ticks using a known clock and supply exact
decimals instead of floating-point numbers. The reader accepts no URLs,
directories or globs. It uses temporary local copies and holds the table
in memory. Keep inputs small enough to fit.

## Save an imported observation

With `kinelab` on your path, run this in an empty directory.

```sh
kinelab ingest --demo
```

Check the two rows, centimetres to metres and 1/60 second per tick. Run the
last line to save the import. The same confirmation returns the same ID.
The receipt stays in `.imports-demo/` in the current directory. Add `--json`
for scripts. A preview writes nothing.

From the checkout, try a file and an operator-approved mapping.

```sh
uv run --locked kinelab ingest examples/csv-preview/distance.csv \
  --profile examples/csv-preview/distance.toml --project study --split demo \
  --source measurements --mapping profile --policy examples/csv-preview/import.json
```

Review the conversion before adding `--apply` with the displayed ID.
Use a trusted policy for the project and both file digests. If a file changes,
get the new inputs approved and preview again. Use the same stable local
directory for both steps. You can choose it with `--store`.

A Python host can keep a mapped row with its original file and mapping digests.
The synthetic example saves row 2, clip `001`, at 1/15 second with a stride
of 3/4 metre. Run it from the checkout.

```sh
uv run --locked pytest -q tests/test_ingest.py
```

Use `Admission.approve` for exactly the source and mapping with purpose
`import`. Pass the current host project separately to `preview_import` and
`publish_import`. Keep the reader, policy and local store stable during each call.

Publication checks both files again. If either changed, review a new preview.
Each import stays separate from executed runs. A supplied engine revision
is a label and leaves execution unverified.

## Preview an approved CSV

From the repository root, check the [two-row sample](examples/csv-preview/).

```sh
uv run --locked kinelab preview-csv \
  --policy examples/csv-preview/policy.json --source measurements --split demo \
  < examples/csv-preview/measurements.csv
```

Expect two distinct interval IDs. The preview keeps `001` and `1` separate.
It checks every row, summarizes up to five and saves nothing. It suggests
columns without interpreting values, units or timing.

Use a trusted operator’s catalog and an approved UTF-8 CSV. The catalog must
list the source, digest, split, participants and preview permission. Keep
the catalog separate from the export. Only sources without parents are
supported. The catalog limit is 1 MiB and the CSV limit is 8 MiB.

The header needs `interval_id`, `metric_id` and `value`. The `unit` column is
optional. Row 1 is the header. A quoted record spanning lines counts as
one row. Correct the named field and get the revised file approved before
retrying. A preview exits 0. A refusal exits 2.

## Review the decision rules before scoring

Run the example checks from the checkout.

```sh
uv run --locked pytest -q tests/test_hypothesis.py
```

The example asks whether heel drift falls by at least 0.1 mm. A smaller
reduction would fail that rule. The result stays empty during review.

Use `review_decision` to inspect a draft. Have the reviewer check the
question, units, baseline, exclusions and limits against the evidence.
Keep the approved digest separately. A digest from the draft alone
cannot establish approval.

Use `verify_decision` with that approval, the active policy and the
completed candidate receipt before scoring. If a limit changes, request
a new review. Neither call scores a run or selects a model.

## Check a study sample before assigning trials

Run the synthetic checks from the checkout. One example needs another
stop and two matching controls. The check lists both shortages without
assigning a trial.

```sh
uv run --locked pytest -q tests/test_balance.py
```

Use `check_balance` with a fixed roster, quotas by role and action, a reuse
cap and tolerances for the mean and population standard deviation relative
to controls. Choose whether a zero reference blocks or requires an exact zero.

Supply original recording digests. Changing a label cannot create a new
source. Repeats count against the cap. Sharing a source across groups or
strata blocks the sample even when repeats are allowed.

### Ask what the study still needs

As the study owner, ask “Which recordings should we collect next?”
Then ask “What’s missing for group 1?” Start one temporary stdio server.

```sh
uv run --locked --extra mcp python examples/study_supply.py --serve
```

Use `study_supply` with no arguments. Pass the returned `turn_ref` and
`group` number for a follow-up. The first group has 2 of 8 study sources
and 2 of 5 controls. Collect 6 study recordings and check the 3 missing
controls separately. The pools overlap. Replace shared recordings in one
pool and recheck both before assigning trials.

For the same answer in the terminal, omit `--serve`. Use `--json` for
structured counts. This synthetic example always plays the owner.
A real host must bind the report and live owner check to one connection.
Provide unmatched examples separately. After access returns, ask for a
fresh overview. Raters cannot read this report. No call creates assignments.

## Inspect a pair of synthetic reaches

Run `python examples/reach.py > reaches.json` from the checkout.
The file contains two 60-frame clips, `left` and `right`, at 30 fps.
Each frame has 15 points in metres, with Y pointing up. Compare wrist
height at index 5 and the fixed feet at indices 11 and 14, starting at
zero. One reach starts six frames later. This is a practice pair.
It contains no participant results or answer key.

## Reopen a blind sequence

Run `uv run --locked python examples/blind_trials.py` to create and reopen
a temporary study. You see six trials for one rater. Each trial has three
random tokens. A new demonstration creates fresh tokens.

The example simulates approval and receipt checks. In your host, authenticate
the rater, verify both runs and pass their IDs and an independently approved
protocol digest to `assign_trials`. Retain the private store and protocol.
Give the client only `trials_for` that rater. Keep the seed, filenames,
source labels and answer key on the server.

The two raters see opposite sides for each source. Each sees the candidate
on the left three times. Repeated frames count against the reuse cap and
add no trials. This example collects no responses.

## Watch two reaches in chat or offline

Build the viewer from a trusted checkout. Open `studio/reach/dist/reaches.html`
and press **Play**. Try **Side** to compare the knee bends. Both views
share a clock. Open **Movement details** for the text readings.

```sh
npm --prefix studio ci --ignore-scripts
node studio/reach/build.mjs
uv run --locked python examples/reach_view.py > studio/reach/dist/reaches.html
```

For a temporary MCP session, start the following process from the checkout
with a stdio client. Call `view_reach` with `{}`. Clients that support MCP Apps
can show the same page. Ask with `{"details":true}` for the difference in
hip movement onset. Close the client to stop the example.

```sh
uv run --locked --extra mcp python examples/reach_view.py --serve
```

The example uses 15 synthetic points and a 22-bone subset of
[VRM Humanoid](https://github.com/vrm-c/vrm-specification/blob/master/specification/VRMC_vrm-1.0/humanoid.md).
The extra pivots and outlines illustrate the body. They can't establish
contact. This example accepts no recordings and saves no votes.

### Try your own model

Select **Use model** in the viewer and choose a trusted local file up to
32 MiB. Use a skinned GLB with VRM bone names or a VRM 1.0 humanoid map.
Keep textures and geometry inside the file. The model needs a straight
T-pose with Y up, the left arm pointing along positive X and both feet down.

The viewer fits hip height and applies the example’s arm and leg rotations
to both views. Different proportions can change where the hands and feet
appear. Readings still come from the synthetic motion. The model stays
in this page. **Remove model** or reload to return to the wireframes.
If your chat client blocks file selection, open the offline page.

## Compare two reaches by eye

When you need to judge motion, try this optional synthetic practice study
from a checkout. Use a WebGL 2 browser on a trusted machine. Anyone on the
machine can use the same disposable session while the server is running.

```sh
npm --prefix studio ci --ignore-scripts
npm --prefix studio run build
uv run --locked --extra study python examples/blind_host.py
```

Open http://127.0.0.1:8000/ in one tab. Press **Play**, pause, then choose
**Reach at 1 s**. Both figures show frame 30. Turn the view or use the
arrow keys on the slider. Choose **Left** or **Right**, then
**Finish practice**. Practice records no vote.

On a scored pair, choose a side and press **Save choice**. Wait for the
confirmed choice. If the reply is lost, use **Check progress** before
trying again. **Skip and take a break** leaves this pair unanswered.
**Resume** returns to it. Reloading keeps confirmed votes while the host
runs. Stop with Ctrl+C to discard the session.

## Recognize a movement in a blind trial

Use the same browser and installation as [the paired study](#compare-two-reaches-by-eye).
This separate example is for one participant on a trusted machine.
Anyone on the machine can answer while the host is running.

```sh
(cd studio && node_modules/.bin/vite build roster)
uv run --locked --extra study python examples/identify.py
```

Open http://127.0.0.1:8017/ in one tab. Choose **Play** to see a reach
and a dip. **Next subject** cycles through six examples. Select a name
and **Finish practice**. This choice does not count.

On a scored movement, use the arrow keys to select a name or **Not sure**
to abstain. Tab to **Save choice** and press Enter. Check the saved count.
If you lose the reply, choose **Resume** before answering again. Reloading
returns to the next unanswered movement. Stop with Ctrl+C to discard the
session. Restart for a new order. If the roster check fails, restore the
original example and build again.

## Save a blind rating

A local host with the `study` extra can resume a rater's next trial
after a lost reply. Keep the assignment store and database private.
Reopen the same assignments on restart. Issue each rater only their own
fresh bearer token from `app.state.sessions[rater]` through a trusted
channel. Keep these tokens out of chat, URLs and logs.

```python
import uvicorn
from kinelab.ratings import rating_app

app = rating_app(database, assignments)
uvicorn.run(app, host="127.0.0.1", port=8000, proxy_headers=False)
```

Run one worker. Send `Origin: http://127.0.0.1:8000` and
`Authorization: Bearer <session>` with both requests. POST to
`/resume` for the saved count and next blind trial. POST to `/ratings`
with the trial's `token` and a `choice` of `left` or `right` as JSON.
Only advance after a confirmed save or a resume. A null next trial
means the sequence is complete.

If a reply goes missing, send the same choice again or resume.
A different choice returns `choice_conflict` and keeps the original.
For `resume_required`, check the store and resume. For `access_denied`,
ask the host to check the session.

### Check the control trial first

A study owner can use `kinelab.controls.ControlTrial` with the same
rating host. Predeclare separate control and scored recordings, the
minimum number of independent sources and the largest allowed imbalance
in `ControlProtocol`. Supply a current grant with the verified stimulus
digest, approved protocol and both pairs of run IDs.

1. Serve `trial.collect()` through `rating_app` for the control round.
2. Call `trial.review()`. Incomplete or too few independent recordings
   give `insufficient`. An excess of votes for one side or one reference
   for any rater gives `failed`. Neither result opens scoring.
3. Review the evidence. For a passing round, the owner can include the
   result fingerprint in the grant. Serve only assignments returned by
   `trial.release()`. A late withdrawal may leave a private assignment
   on disk. Never serve it directly.

Changed answers, stimuli or rules require another check. A passing
control says nothing about which movement people prefer.

### Close a fixed panel

The study owner can use `kinelab.analysis` to count each source once.
Before collection choose `AnalysisPlan(design, "realism")` for preference
or `AnalysisPlan(design, "identification", labels)` for accuracy with a
fixed tuple of labels. Build the trial with `plan.protocol` and approve
its fingerprint. Complete the control and scored rounds.

With `analysis = StudyAnalysis(plan, trial)`, call `analysis.preview()`
and compare the digest with the independently approved export. Only then
call `analysis.close(approved_export=digest)`. To check it again, use
`analysis.reopen(approved_export=digest)`. For identification, supply
`identifications=rows` to all three calls. Each row in that tuple is an
`Identification(rater, token, label)`. An explicit `None` counts as
incorrect. A missing response blocks the result.

The effect averages the per-source fractions. The 95% bound assumes
independent recordings and applies only to these raters. Confusion rows
follow the true labels and columns follow responses in plan order.
Abstentions are separate. Retain the private `.closed` export, grants,
assignments, database and original responses together on trusted storage.
If approval changes after saving, the file may remain. Recheck before use.

### Inspect one movement cue after closure

An authorized analyst can compare one measured cue for correct and
missed identifications. Keep the cases private. The difference is the
mean for correct responses minus the mean for misses. Each recording
counts once within each group. Abstentions stay separate. An empty
group leaves the difference unknown.

In `kinelab.forensics`, verify each recording against its original.
Use `CueWindow.pin(source_sha256, events, tick=tick)` once per source.
Build a `CuePlan` with the approved export digest, event, metric, unit
and tuple of pins. Independently approve its fingerprint.

Call `compare_cue(analysis, rows, plan, revision=revision, grant=grant, load=load)`.
The host supplies verified event lists by window and returns the approved
fingerprint only while the analyst has access. Advance a single revision
atomically on every change to consent, evidence, closure and access,
including regrant. Return `None` during updates. Without that guarantee,
leave this check disabled. On `cue_unavailable`, recheck the grant and
recordings. This is an exploratory comparison. It cannot explain a vote.

### Ask about a closed study in chat

Try a temporary synthetic panel from the checkout.

```sh
uv sync --locked --extra mcp --extra study
.venv/bin/python examples/study_chat.py
"$PWD/.venv/bin/python" "$PWD/examples/study_chat.py" --serve
```

The second line prints both checks offline. Use the last line as a
temporary stdio command with expanded paths. Ask “What did this panel
find? Why are there more ratings than recordings?” Call `study_analysis`
without arguments. Two raters scored six recordings. The planned result
was two thirds correct. The 95% interval spans about 11% to 100% under
the independent recording assumption for this fixed panel.

Ask “Where can I check that?” Pass the returned `turn_ref` and `citation`
together to the same tool. The exploratory check reports 2 cm of drift
at sample 8 in clip-2. This cannot explain why anyone chose an answer.
On `cue_unavailable`, use the verified aggregate alone. Ask the owner to
check the source mapping before trying the interval again.

The client has no individual answers, votes, export or write tools. Close
the connection to discard the example. A live host binds one analyst to
a closed study and a display-safe interval. It must advance one revision
atomically on every grant, consent or evidence change, including renewed
access. Return `None` during an update.

### Restore an open panel in isolation

Use the study extra and run this synthetic drill from the checkout.

```sh
uv run --locked --extra study pytest -q tests/test_recovery_drill.py
```

A second choice arrives during backup. The restored panel offers that trial
again. The live panel already has the answer and offers the next trial.
The test checks both assignments and counts.

For a dedicated open panel, use private, stable directories and a current
permission revision. Advance it on every grant or withdrawal change,
including renewals. Return `None` while the status is unknown. Keep this
authority available even if the study database is lost.

```python
from kinelab.recovery_drill import backup_study, restore_study

pin = backup_study(trial, stimulus, backup_dir, revision=revision)
copy = restore_study(trial, backup_dir, pin, new_dir, revision=revision)
```

Keep the trusted pin apart from the backup. Both contain responses and
need the same access and retention limits. Reserve new directories for
each attempt. If either call fails, leave the working study alone.
Treat any partial output as private and unusable.

Before opening sessions, stop writes and compare `pin.answers` with the
last confirmed rows in study, rater and trial order. Reconcile later and
unacknowledged saves and recheck withdrawals. If you cannot account for
a response, keep the copy isolated. Closed exports and shared databases
are outside this drill. There is no automatic switchover.

### Withdraw from a panel

Ask the study owner for a private preview. It lists the purpose, retention
periods, affected counts and whether a frozen export needs review. Only
confirm if you want access to end for both rounds. This stops further use
of the panel. It leaves earlier responses and the original export intact.

The host keeps the identity mapping separate. Bind the participant's
pseudonym to the approved panel and retention periods in days.

```python
from kinelab.privacy import Withdrawal

request = Withdrawal(analysis, rater, days, backup_days, current, revision)
notice = request.preview()
```

Have `current()` return the independently approved `request.scope`.
Use a side-effect-free `revision()` that returns a nonnegative integer.
Advance it atomically on each study or participant permission change,
including reapproval. Return `None` while updating. Show the notice to the
participant privately. Only after confirmation call
`request.withdraw(confirmation=notice.confirmation)`. A changed approval
or count needs another preview. A prior withdrawal returns its receipt.

Keep the audit record restricted. The owner enforces expiry and restricts
earlier copies and any unsealed identification responses held elsewhere.
Reapply withdrawals before reopening a backup. An earlier reader or backup
can still expose withdrawn responses. If the database and export disagree,
restore a matching pair and check withdrawals again.

## Preview an experiment

Run this example to see what a synthetic measurement would use and produce.

```sh
uv run --locked python examples/preview.py
```

The example creates temporary sample files and prints a JSON plan. It
requests a small CPU job with one motion input and a measurement as output.
No job starts. Discard the plan to cancel. Each new temporary project has
its own fingerprint. A host must recheck the inputs and obtain approval
for that exact plan before it can run anything.

### Ask for one approved measurement in chat

Use a tools-only client with no shell or file access to the operator's
directory. From the checkout, create a new synthetic request.

```sh
uv run --locked --extra mcp python examples/approved_action.py sample-count --init
```

Run the same command with `--serve` in place of `--init` as a temporary
stdio server. Ask “What will this count, what will it save and how can
I stop it?” The client uses `get_review` then `preview_action`. Compare
the request reference with the operator's preview. Saying yes in chat
leaves the request unsent.

The operator can approve that reference for five minutes in another
terminal. Replace `REF` with the exact reference after checking the effect.

```sh
uv run --locked --extra mcp python examples/approved_action.py sample-count --approve REF
```

Ask the client to submit the preview once. If the reply is lost, ask
for `action_status` using the same reference. A retry of `submit_action`
returns the same completed count. Withholding approval prevents a launch.
A running count may finish. Close the connection to stop the server.

The example fixes the caller and counts bytes. Your host must authenticate
the caller, protect the operator directory and supply the approval check.
Leave these tools disabled on a read-only connection.

### Check a job after a lost reply

Ask “Did the measurement finish? What was saved, and what should I do
next?” The host can offer `job_status` for one approved request. It takes
no arguments. It cannot submit, resume or cancel work.

Try it with a new synthetic sample. Run the start command once through
the host CPU queue on shared machines. The new folder keeps the inputs,
result and receipt for the next session.

```sh
mkdir -p .local
uv run --locked --extra mcp python examples/job_status.py .local/sample-job --start
uv run --locked --extra mcp python examples/job_status.py .local/sample-job --json
```

For a temporary stdio connection, use the same folder.

```sh
"$PWD/.venv/bin/python" "$PWD/examples/job_status.py" "$PWD/.local/sample-job" --serve
```

Ask twice. Expect the same request, `complete`, `receipt_verified` and
the same run ID as the terminal. Omit `--json` to read the result as text.
The example assumes the host has finished and checks the saved files on
each lookup. A second start in that directory stops without replacing it.

A live host supplies its own job state. Wait for queued or active work.
Only the host can cancel it. If the effect is unknown, ask the host to
reconcile the original request before submitting anything else.

### Retry the temporary job

Run `uv run --locked python examples/preview.py --retry-sample`.
The example requests the same job twice in one temporary project. Expect
17 bytes, a verified receipt and `same_run` set to true. Each invocation
starts a new project.

A host calling `recover_sample` must keep its original job ID, approval,
plan and stable local receipt store. Only a new ready job starts work.
A running job stays pending. Cancellation or failure marks the job interrupted.
After a lost response, supply the same job to check its saved result.

If the result is unconfirmed, inspect the host and receipt before any new
attempt. Never assign a fresh ID just to bypass missing proof. A verified
receipt confirms the sample output only.

### Resume a synthetic batch

A Python host can resume two measurements after the first one finishes.
Run this example from the test suite on a local POSIX host.

```sh
uv run --locked pytest -q tests/test_batch.py
```

The host creates a `Shard` for each job ID, preview service and plan.
Keep the original ordered tuple, absolute store, approval fingerprint
and job states. Call `Batch(store, shards).resume` with the current
approval and host state providers. Only the unfinished measurement runs
after the interruption. The first receipt and output stay in place.

Every step checks the inputs of all shards and verifies prior receipts.
Use this for small batches. If a parent is revoked, stop before opening
the checkpoint. If a claim is missing but a result remains, reconcile
the original request with the host. If all local records disappear, the
host must still know which jobs already ran.

### Run the temporary sample

On a local POSIX host with `/usr/bin/wc`, use the explicit flag to
approve one byte count on the built-in sample. On shared hosts, run
the command through the host CPU queue.

```sh
uv run --locked python examples/preview.py --run-sample
```

Expect 17 bytes and `verified`. The example reopens the receipt and checks
the files before the temporary project disappears. It accepts no custom
inputs. This checks execution and storage only.

For a host integration, supply a trusted registry, a current approval
lookup for the exact plan and a dedicated store. Use `capture` to identify
inputs. Keep the local project root stable and have every writer honor the
same directory lock. The byte counter runs with an empty environment in
a new directory. It requires a trusted executable.

If you see `writer_busy`, wait for the current writer. On
`publication_unconfirmed`, inspect the store and verify the run before
trying again. A repeat can create a new run.

## Find a motion error without a viewer

From the checkout, print the synthetic handoff with a screen reader or
search the text for `Above maximum`.

```sh
uv run --locked python tests/test_event_list.py
```

At sample 8, the receiver's grip force exceeds 5 N. The giver releases at
the same instant, 2/15 second. Sample 9 falls between recorded observations.
It has no source tick and reports neither action.

The Python host must check the caller and study stage, then supply verified
evidence for the exact project, recording revision and interval. A rater
without diagnostic access gets no event text.

## Inspect the handoff in Rerun

From the checkout, export a second synthetic window to a new local file.
This example includes a recorded sample after the exchange, then a gap.

```sh
uv run --locked --extra recording python - <<'SAMPLE'
from pathlib import Path
from kinelab.recording import export_recording
from tests.test_recording import synthetic_recording

sample = synthetic_recording()
result = export_recording(
    sample.events.window, Path("exchange.rrd"), first_sample=7,
    can_inspect=lambda window: window == sample.events.window,
    load=lambda window: sample,
)
print(result.event_text)
SAMPLE
```

Use a separate local profile with analytics disabled before opening the file
in Rerun 0.47.0. Choose `displayed_sample` and pause at 8. The receiver grips
at source tick 4, 2/15 second. The chart shows 6.5 N against a 5 N limit.
Step to 9 for the next recorded pose and 10 for a gap. The chart keeps the
whole series in view. Read the sample text for the current value.

The viewer is optional. Use the plain text example above without it.
A host must authorize diagnostic access before loading and again before
saving. Use a trusted local folder. Existing recordings stay unchanged.

## Find a layer reset

Open the loop question and compare the observed frames with the planned clocks.

```sh
uv run --locked kinelab workspace examples/workspaces/layers.toml --json
uv run --locked python examples/compare_layers.py
uv run --locked python examples/compare_layers.py --json
```

Two facings at six ticks per second need 24 samples over two seconds.
The short exports each miss 12 samples. In the full control, the front
layer loops after one second while the back layer takes two seconds.

The reset example covers every sample. At tick 6 on the left, the back
layer should show frame 2. The candidate shows frame 0. Check both
exports against the plan because they can share the same timing error.
The result describes frame timing only.

For trimmed recordings, `map_pose` adds the lead-in before matching
an exact source tick. Intermediate samples have no corresponding tick.
Clock alignment alone cannot prove that a source observation exists.

## Preview a motion profile

Load an approved mapping with `MotionProfile.model_validate_json(data)`
from `kinelab.events`. Supply its independently approved fingerprint,
observation, coverage and trace to `preview_profile`. Use the profile clock
for the selected tick. Anchor coordinates and tolerances use the frame's
length unit. The preview does not solve contact geometry.

Read `active`, `held`, `reason` and `warnings` before applying settings.
For example, a single control can change color and posture. Declare the
coupling. During a protected reach the preview holds posture while color
can stay active. A root path or timing override stops the preview. The
host checks provenance and decides whether to use the preview.

### Check the movement around a protected pose

A draft can arrive at the required pose with a different step. In the
synthetic reach the hand gap falls from 8 cm to zero. The original hand
travels 3 cm between those samples and the draft travels 5 cm.

With `kinelab.profile_motion`, declare a `MotionPlan` with the recording
clock, joint keys, groups and protected intervals. Verify each source and
map both evaluated streams into the approved frame first. Supply each as
an `Evaluation` with the plan fingerprint and poses in clock order. Call
`compare_motion(plan, reference, draft, approved=digest)` with the
independently approved plan digest.

Check the boundary ticks and the per-joint samples. A missing optional
point leaves its gap and affected travel unknown. Missing required points
or incompatible clocks stop comparison. These distances measure joint
centers. They cannot establish surface contact or decide acceptability.

### Compare one change at a time

Ask for less or more total travel into and out of a protected pose.
The [two-recording example](tests/test_profile_proposals.py) has two
choices. One gives 6 cm and one gives 10 cm. Reversing the goal reverses
the order. Neither score tells you whether contact looks right.

The host supplies a verified original, current parent, settings, plan,
permission revision and local evaluator in `ProposalContext`. Apply the
profile’s active settings at each source tick. Keep the host request
separate from the reply.

```python
from kinelab.profile_proposals import propose, request_proposals, verify_reply

request = request_proposals(host, "try-1", "less_travel")
reply = propose(host, request)
checked = verify_reply(host, request, reply.model_dump(mode="json"))
for choice in checked.candidates:
    print(choice.control, choice.value, choice.reason)
```

Each alternative changes one control to a different allowed endpoint.
Equal totals sort by control name, then value. The default limit is eight
choices and 64 recording evaluations per search. Verification repeats the
search. Missing sides withhold the entire ranking. A stale request needs
a fresh parent and approval.

Only after review, the host can call
`save_preview(root, current, request, reply.model_dump(mode="json"))`.
Use a trusted local store and a callback that returns the current context.
Use a fresh request ID per project for each new question. Retrying an
accepted reply returns its reference without evaluating it again.
A preview never changes the selected character or records a decision.

### Follow one character across recordings

The courier moves from the first slot to the third. The draft hand moves
less on entry (2 cm versus 7 cm) and more on exit (4 cm versus 1 cm).
Try the [two recordings](tests/test_character_cohort.py).

In `kinelab.character_cohort`, pin the original appearance and a motion
plan per recording in a `CohortPlan`. Use recording IDs as coverage
windows. Verify both appearances and the evaluated lineups independently.
Call `compare_character(plan, original, draft, approved=digest)` with the
approved plan digest. A draft can have a parent other than the original.

Check `result.coverage` and `result.status` before ranking. Restore missing
samples or recordings for `incomplete`. A pose held across the entire clip
can leave no transition to measure (`not_applicable`). For `measured`,
use `result.reopen(result.worst.citation)` to check the largest absolute
change, its direction and the sample pair. Less travel alone cannot tell
you which motion to keep.

## Check a required event in Python

Try the [handoff checks](tests/test_authority.py) with a 60 Hz clock.

```sh
uv run --locked pytest -q tests/test_authority.py
```

The example changes the handoff owner or shifts the event by one tick.
Either change stops the check even when drift improves. A separate test
raises one of 100 samples above the limit while the 95th percentile stays
the same. The check compares every sample with the project’s maximum.

A missing trace gives insufficient evidence. Only a policy that explicitly
declares the check inapplicable can skip it. A verified trace establishes
agreement with those event and sampling rules alone.

## Check an imported measurement

Use `kinelab.metric_parity.check_parity` to compare an approved reference
with an import. Supply a `Fixture` for each run, the pinned comparison
reader and the two independently approved receipt hashes in that order.
Each receipt must cover both `observations` and `basis` outputs.

First check the unit, direction, eligible count and denominator in each
window. A change to the measurement rules gives a basis mismatch. Compare
the original numbers within tolerance before rounding them for display.
An interval with no eligible frames has no value.

For example, the toe can stay still in all four frames while the heel
moves 24 mm. A near-still toe is a proxy. Check contact separately before
drawing a conclusion about support. The original scorer owns that measurement.

## Count training examples before mining

Use `TrainingPool.freeze` in Python to count distinct usable windows per
action family. The synthetic example asks for two turns and three walks.
One turn passes, one repeats and one fails quality. No walks were supplied.

```sh
uv run --locked pytest -q tests/test_pool.py
```

The host supplies a stable policy, a digest reader and a recording group for
every source. Put aliases on the same frame axis before counting them.
The check rejects split conflicts and unauthorized ancestry before reading.

A shortage returns counts without an inventory and keeps the previous approval.
On success, save the inventory with `model_dump_json()` and keep its
`fingerprint` separately. Recheck permissions before using any recording.

### Extract eligible windows from approved exports

On macOS, try the synthetic two-person recording and a repeated take.

```sh
uv run --locked pytest -q tests/test_mining.py
```

One turn qualifies. Two windows fail because a partner is hidden or the
floor fit exceeds the limit. The repeated take counts once. The example
still needs one turn and one walk.

In Python, create a `kinelab.mining.MiningJob` with the current policy
provider, source digest lookup, recording groups, frame counts and minimums.
Call `job.run(reader)` with the approved export reader. The fixed extractor
checks each interval against the recording length. Use `report.intervals`
to trace exclusions to source digests and `report.families` to see shortages.

The report has no inventory until all minimums are met. A policy change
stops the queued job. Check access and submit a new request. No model runs.

## Check every participant in a recording

Use `kinelab.quality.check_quality` in Python when you have visibility
intervals and measurements for each participant. Define the required
participants, frame range and limits in a `QualityPlan`. The first frame
is included. The end frame is excluded.

For example, a plan might allow ten consecutive hidden frames. Two
five-frame gaps separated by a visible frame stay within that limit.
Eleven consecutive hidden frames for either participant block the pair.

Inspect the counts for visibility, floor, reprojection, recovery and
clearance. A missing observation needs more evidence. A failed reading
exceeds the project's limit. Check units before comparing values.
Kinelab does not infer poses or choose thresholds for you.

## Turn off one preprocessing step

Use `kinelab.ablation.ablate` to check the effect of removing line feeds
or spaces in a synthetic byte count. Freeze the project, policy revision,
source digest per split and both sets of preprocessing flags in an
`AblationPlan`. Only the named factor may change from true to false.

Supply a project admission gate, a stable reader and an approval check for
the plan fingerprint. The runner measures both versions with the same byte
counter. Save the plan and each returned receipt. A zero means the count
stayed the same. A negative effect means the second version had fewer bytes.
This example cannot tell you whether a model improved.

If approval or a source changes, check all splits before trying again.
Use independent inputs and a new approval for a changed plan.

## Count lines in a restricted preview

On macOS you can count newline bytes in one admitted synthetic input.
Pass your current admission gate, preview inventory and trusted byte reader
to `kinelab.isolation.count_lines(admission, inventory, reader)`.
For example, the bytes `b"a\nb\n"` return 2.

The host checks the inventory and copies the approved bytes into a temporary
folder. Only the fixed system line counter runs under the macOS sandbox.
It can read the copy and write in a disposable output folder. The Python
host, policy, reader and system binaries remain trusted. This example
doesn't run third-party code or authorize private jobs.

If sandbox-exec is absent or the profile fails, you get
`isolation_unavailable`. Check the macOS runtime before retrying.
There's no unrestricted fallback.

## Read approved training windows

A count of two lines cannot tell you which frames they describe. The
[synthetic export](tests/test_capability.py) has a walk and a turn.
The turn starts at frame 10 and ends at frame 20. On macOS, try the
restricted export and reopen its receipt.

```sh
uv run --locked pytest -q tests/test_capability.py
```

Each line has an interval ID, one tab and a JSON window, then a newline.
The host must approve one source for training on the training split.
Pass that admission, inventory and trusted reader to
`kinelab.capability.export_windows` with `provider="cut", version="v1"`.
This version identifies the adapter. Preview its fixed command with
`preview_provider("cut", "v1")`. A preview never launches the tool.

The macOS profile restricts the system command to a temporary copy.
The reader checks each returned row against the original source and
approved participants. Keep the original file and verify its receipt.
Apply the quality and eligibility checks before training. An unsupported
host stops with `isolation_unavailable`.

## Resume a synthetic fit

Run `uv run --locked python examples/training_resume.py`. The example
fits a line to a growing series on the CPU. It saves the first step,
opens that checkpoint and resumes at step two. You should see three
losses and `"matched": true`. The final checkpoint matches the one from
an uninterrupted run. Both temporary directories disappear on exit.

For each run, give `train_step` a dedicated local POSIX directory and
retain the last returned reference separately. Keep the directory and
its attempt markers together. Bind the approved recipe to your trainer,
data providers and CPU slot. The host must keep permissions and inputs
stable during each operation. Use `inspect_checkpoint` for a read-only
check of the saved state and its parents.

A changed source, split, mask or model needs a new approved run. Keep
the old checkpoints. If you see `attempt_unconfirmed_reconcile_required`,
check whether the trainer ran and account for the cost before starting
a new run. Retrying that step will stop at the saved attempt marker.

## Compare two saved models

Try the synthetic comparison in a temporary store.

```sh
uv run --locked --extra analysis python examples/model_review.py
uv run --locked --extra analysis python examples/model_review.py --json
```

The candidate reduces mean absolute error by about 0.896 on development
data and increases it by 1.625 on validation data. Each split has two
independent recordings and six noise trials. The recommendation stays
`withheld`. Check the validation rows and the untouched signal before
judging the average. Event checks are inapplicable in this scalar example.
Each command trains fresh synthetic models and removes the temporary store.

Use `compare_models` with a new, dedicated evaluation directory containing
the `kept` and `candidate` checkpoint stores. Freeze both references, the
development and validation groups, original recording digests and playback
digests in a `ReviewPlan`. The host approves its fingerprint and supplies the
reader, predictor and any required movement evidence. The host must identify
related recordings and re-encoded copies.

The synthetic reader uses space-separated numeric samples. Compare each
model with the same noise, untouched input and endpoints. Check each peak
at both models' worst frames. When the candidate sees future samples,
include a moving average with the same context. Count independent sources
separately from repeated noise trials.

Install the `analysis` extra for the statistical check. A missing cohort,
a required control without a result or a worse peak withholds the
recommendation. Even `human_review` leaves the kept model unchanged.
If the attempt stops after reservation, reconcile `evaluation.used`
before approving another evaluation. Keep the original store intact.

### Ask about a saved comparison in the same chat

Ask “What changed at this stop? Which model comparison can I check?”
Then ask “Why was the candidate withheld? Show a validation example
and the untouched recording.” The model study is separate. It cannot
explain the stop.

Use a new temporary directory. The preparation step trains two small
synthetic models once and saves the digest in a shell variable.

```sh
uv sync --locked --extra mcp --extra analysis
report="$(mktemp -d)/review.json"
digest=$(.venv/bin/python examples/model_chat.py --prepare "$report")
.venv/bin/python -m json.tool "$report"
```

Review the result before approving it for this session. For the offline
answer run the first command. For temporary stdio use the second command
with expanded paths and the approved digest.

```sh
.venv/bin/python examples/model_chat.py "$report" --approve "$digest"
"$PWD/.venv/bin/python" "$PWD/examples/model_chat.py" "$report" --approve "$digest" --serve
```

The client uses the turn from `answer_review` for `model_comparison`.
Ask for `view="validation"` on the same turn. Each split has six noise
trials across two recordings. Error fell on development data but rose
on validation data. The candidate also saw one more future sample.
Read the control and the untouched row before drawing conclusions.

These calls never train or promote a model. Return to `answer_review`
for the same stop. If the report changes, stop the client and ask the
owner to verify the approved copy before reconnecting. The temporary
report remains on disk after the client closes.

For live use, bind a display-safe report to the current reviewer,
project, selection and turn. Advance the revision on every access or
evidence change, including renewed access. Return `None` during updates.

## Inspect the first measurement change

[Ask in chat why two lower readings mean different things](#follow-a-number-back-to-both-runs).
To check the synthetic readings offline, run these commands from the checkout.

```sh
uv run --locked python examples/decision.py complete
uv run --locked python examples/decision.py missing
uv run --locked python examples/decision.py unverified --json
```

Delay fell from two minutes to zero. Arrival also fell, but this example
prefers a later arrival. The difference always subtracts baseline from candidate.

The second example has a missing arrival time, zero delay and unchanged
departure. The third lacks verified evidence and returns no rows.
The synthetic files are temporary. Add `--json` to any case for scripts.

For a local host, pass the approved `comparison_evidence` and
`preview_comparison` results into `decision_view` with one planned
sample per measure and interval. Each mapped value must equal the exact
decimal representation of its observation. A rounded approximation stops
the comparison. The example illustrates display and verification only.

## Check for a loss across recordings

Run `uv run --locked --extra analysis python examples/paired_loss.py`.
Five synthetic windows come from three independent recordings. Error rose by
4 m on average, beyond the example's 1 m allowance. Greater reach can't
cancel that loss. The result is blocked.

Supply the groups, planned metrics, preferred directions, tolerances, minimum
support and seed in advance. The caller must verify independence. Kinelab
averages candidate minus baseline within each group and weights groups equally.
A loss must strictly exceed the allowance to count. The check uses exact
differences of the supplied floating-point values before rounding for display.

The optional analysis package uses SciPy to resample group means with a fixed
seed. The 95% percentile interval describes uncertainty. It doesn't decide
the result or test significance. Too few groups yield insufficient support.
Missing pairs stop the check.

## Which interface can I use?

Add `--json` to Kinelab commands for scripts. Separate read-only MCP servers
provide comparison summaries and review questions.

| Task | Screen | Command | Your decision | If the check stops |
|---|---|---|---|---|
| Read windows | [Restricted export](#read-approved-training-windows) | Python `export_windows` | Approve one training source | `unknown_provider` — check the adapter name and version |
| Turn off one step | [Synthetic byte count](#turn-off-one-preprocessing-step) | Python `ablate` | Freeze both settings and approve each source | `invalid_attribution` — change only the named factor |
| Count lines | Python on macOS | `count_lines` | Approve one preview input | `isolation_unavailable` — check the runtime |
| Extract eligible windows | [macOS sample](#extract-eligible-windows-from-approved-exports) | Python `MiningJob.run` | Approve the training sources | `stale_policy` — recheck access and submit again |
| Submit one count | Optional MCP | `preview_action`, `submit_action`, `action_status` | Verify caller and separate operator approval | `unsent` — check approval before submitting |
| Resume training | Python only | `kinelab.training_run` | Bind a trainer to the recipe and retain the checkpoint reference | `recipe_changed_restart_required` — keep the checkpoint and start a new approved run |
| Ask about a withheld model | [Saved comparison](#ask-about-a-saved-comparison-in-the-same-chat) | MCP `model_comparison` | Choose and approve the report | `unavailable` — verify the report and reconnect |
| Compare two models | [Host requirements](#compare-two-saved-models) | Python `compare_models` | Pin the models and independent sources | `split_conflict` — check both source catalogs |
| Check an imported measurement | Python only | `kinelab.metric_parity` | Pin both receipts and supply both measurement rules | `basis_mismatch` — reconcile definitions before comparing values |
| Count training examples | Python only | `kinelab.pool` | Choose recording groups, quality limits and family minima | `split_conflict` — check recording and participant assignments |
| Check a summary | [Two synthetic splits](#check-which-intervals-support-a-summary) | `open_result_bundle` in Python | Choose the approved binding | `missing_companion` — obtain the matching interval CSV |
| Check a recording | Python only | `check_quality` | Choose the required participants and limits | `blocked` — check missing, failed and incompatible readings |
| Check a layer reset in chat | [Temporary connection](examples/trial-client.md#continue-after-checking-the-replay) | MCP `inspect_check` with `layer-timing` | Choose the project | `unavailable` — reopen the question and use its new turn |
| Investigate a stop | [One chat](#follow-one-stop-from-chat-to-the-source) | MCP `answer_review` or `examples/investigate.py --answer` | Review the scope and choose whether to return | `artifact_changed` — restore approved inputs and reconnect |
| Compare allowed changes | [Draft alternatives](#ask-for-a-smaller-or-larger-movement) | MCP `propose_variations` and `inspect_proposal` or `--propose` | Approve the draft and choose any edit | `unavailable` — check access and reopen the current draft |
| Check a shared character choice | [Hand comparison](#ask-why-a-variation-was-rejected) | MCP `inspect_character_choice` and `inspect_hand_measurements` | Approve the recording and choose whether to share one note | `unavailable` — check positions separately or reconnect after approval |
| Ask about a character change | [Draft in chat](#ask-about-a-draft-in-chat) | MCP `inspect_character` | Approve the draft and choose whether to open a frame | `unavailable` — check the recording and start a fresh review |
| Save a reason | [Hand comparison](#reopen-the-exact-hand-movement) | `character_note.py --import-note` | Review and import the choice yourself | `stale_decision` — reopen history before making a new choice |
| Try a character change | [Paired view and local draft](#try-a-character-change-at-the-cited-stop) | Python `inspect_draft` | Choose an edit and save locally | `invalid_draft` — reopen the current citation and check the draft |
| Reopen a cited frame | [Terminal example](#check-the-positions-without-a-viewer) or [paired view](#see-the-positions-behind-the-answer) | Python `replay` | Approve the current reviewer and moment | `replay_unavailable` — reopen the citation |
| Compare nearby frames | [Synthetic contact](#compare-the-frames-around-contact) | `inspect_neighbors` and offline HTML | Supply an approved diagnostic window | `stale` — reopen the same event with verified sources |
| Export a replay | Python and optional Rerun viewer | `export_recording` | Authorize diagnostics and choose a new file | `recording_extra_missing` — open the text event list |
| Read events | Python or plain text | `render_event_list` | Choose an approved window | `diagnostics_denied` — check the role and study stage |
| Verify an older receipt | [Local example](#verify-an-older-receipt) | Python `RecordPin.verify` | Supply a trusted digest | `view_mismatch` — omit the store and rebuild separately |
| Rebuild a figure | [Synthetic plot](#rebuild-a-cited-figure) | Python `rebuild_figure` | Approve the plan and plotter | `figure_mismatch` — check the series and keep the original |
| Check a table value | [Synthetic draft](#check-a-table-value) | `check_claims` in Python | Verify the source and decide whether to publish | `claim_mismatch` — compare the quoted value with the saved row |
| Check layer clocks | [Loop example](#find-a-layer-reset) | `compare_layers` in Python | Freeze the clocks and facings | `missing_clock` — supply each layer clock |
| Find a violation | [Keyboard example](#find-the-first-violation) | MCP `review_incident` or `examples/review_incidents.py --json` | Only the reviewer can seek | `stale` — restore the approved evidence and reopen |
| Inspect a change | [Local comparison](#inspect-the-first-measurement-change) | `python examples/decision.py complete --json` | Choose preferred directions | `missing_measurement` — restore both measurements |
| Compare paired losses | [Synthetic example](#check-for-a-loss-across-recordings) | `check_regression` | Declare independent groups and limits | `analysis_unavailable` — install the analysis extra |
| Compare one setting | [Bounded alternatives](#compare-one-change-at-a-time) | Python `request_proposals` and `propose` | Approve the host request and any saved preview | `stale_request` — recheck the parent and request fresh options |
| Follow a character | [Two recordings](#follow-one-character-across-recordings) | Python `compare_character` | Approve the original and all required recordings | `unknown_transition` — check the measurements and request a current citation |
| Measure changes around a pose | [Protected poses](#check-the-movement-around-a-protected-pose) | Python `compare_motion` | Approve the plan and both mappings | `incompatible_profiles` — check the profiles and frame before comparing |
| Preview a motion profile | [Profile mapping](#preview-a-motion-profile) | Python `preview_profile` | Pin the mapping, observation and trace | `profile_changed` — check the approved revision |
| Check required events | Python only | `check_authority` | Set exact events and limits | `event_mismatch` — inspect the first affected interval |
| Try a replacement export | [Chat or terminal](#try-another-export-in-the-same-chat) | MCP `preview_repeat` | Host selects the candidate and confirms saves separately | `unavailable` — recheck both mappings and grants |
| Count recordings | [Chat or terminal](#count-independent-recordings-in-chat) | MCP `inspect_support` or `examples/review_support.py --json` | Approve source assignments | `support_unknown` — verify both runs and reopen |
| Trace a timing change | [Chat or sample client](#follow-a-number-back-to-both-runs) | MCP `inspect_check` for each permitted reading | Choose a verified comparison | `missing_measurement` — restore the missing reading and reopen |
| Reopen a comparison | [Chat or terminal](#return-to-the-same-comparison) | `kinelab.reopen` then MCP `get_review` and `inspect_check` | Retain the reference and authorize access | `catalog_changed` — restore the approved pair |
| Identify both runs | [Chat or terminal](#identify-the-runs-behind-the-counts) | MCP `inspect_check` for coverage or `kinelab.tracking` | Allow receipt digests | `runs_unavailable` — request a review with run summaries |
| Check a later frame | [Frame example](#check-a-later-frame-in-chat) | MCP `cite_moment` | Keep the approved request in the host | `moment_unavailable` — verify both frames |
| Resume a question | [New chat or terminal](#resume-a-question-in-a-new-chat) | MCP `get_review` or `examples/resume_review.py --json` | Reauthorize the exact request | `request_unavailable` — verify access and evidence |
| Check a suggested cause | [Chat or sample client](#check-a-suggested-explanation) | MCP `prepare_reply` | Inspect the original recording and decide | `check_unavailable` — reopen the approved review |
| Check the selected stop | [Chat or sample client](#ask-about-a-stop-in-chat) | MCP `get_review` then `inspect_check` | Choose an approved launch | `check_unavailable` — check access and reconnect |
| Compare saved runs | Terminal or MCP | `summary` or `comparison_summary` | Choose one trusted comparison | `catalog_changed` — check the catalog and reconnect |
| List permitted questions | [Role preview](#list-questions-for-one-role) | `python -m kinelab.context` or MCP `overview` | Choose a trusted launch file | `list_changed` — restart from the first page |
| Inspect a question | [Role preview](#list-questions-for-one-role) for availability | MCP `get_review` | Choose the question at launch | `unavailable` — check access and reconnect |
| List reviews | [Terminal](examples/workspaces/#switch-projects-offline) | `workspace` | Choose a trusted project file | `invalid` — check the file and review IDs |
| Check intervals | [Terminal](examples/locomotion-demo/#restore-a-missing-interval) | `preflight` | Keep the original plan | `blocked` — restore missing intervals and retry |
| Save an import | [Local form](#correct-a-mapping-in-your-browser) or `kinelab ingest --demo` | `kinelab.ingest` | Approve the project, file and mapping | `stale_input` — review the changed file and preview again |
| Preview two exports | Python only | `preview_comparison` | Approve both exports, mappings and the plan | `plan_mismatch` — restore the approved sample list |
| Compare CSV and Parquet | [Local sample](#reuse-the-profile-for-parquet) | `replay_parquet` in Python | Approve every part and its order | `stale_input` — recheck the whole inventory |
| Replay a mapping | Terminal | `preview-csv --profile` | Supply the approved profile and digest | `schema_changed` or `stale_mapping` — review the columns and profile |
| Preview columns | Terminal | `preview-csv` | Choose an approved source and split | `stale_input` — recover the approved file. For `missing_value`, correct the named field and renew approval |
| Read a shared choice | [Fresh chat](examples/trial-client.md#resume-a-shared-decision-in-a-fresh-chat) | MCP `get_decision` or local `--reopen` | Only the owner can share or withdraw the note | `decision_unavailable` — check sharing and reopen the approved review |
| Verify decision rules | Python only | `verify_decision` | Supply the current approval and receipt | `approval_mismatch` — review the changed rules |
| Reopen blind trials | [Local example](#reopen-a-blind-sequence) | `assign_trials` in Python | Approve the protocol and both runs | `assignment_conflict` — reopen the original study |
| Check shortages | [Owner example](#ask-what-the-study-still-needs) | MCP `study_supply` | Supply the approved design and owner access | `blocked` — collect independent recordings and recheck |
| Compare two reaches | [Browser practice](#compare-two-reaches-by-eye) | Local demo with WebGL 2 | Judge the motion yourself | **Check progress** before retrying an uncertain save |
| Recognize a movement | [Local practice](#recognize-a-movement-in-a-blind-trial) | Participant only | Choose or abstain yourself | `roster_mismatch` — restore the approved example and rebuild |
| Save a blind rating | [Local host](#save-a-blind-rating) | `rating_app` | Make the choice yourself | `choice_conflict` — resume with the first choice saved |
| Restore a study | [Synthetic drill](#restore-an-open-panel-in-isolation) | Python `backup_study` and `restore_study` | Reconcile later writes and withdrawals | `recovery_unavailable` — check the backup and retry in a fresh directory |
| Withdraw from a panel | [Study host](#withdraw-from-a-panel) | `Withdrawal` in Python | Participant confirms the notice | `withdrawal_unavailable` — verify both grants and the restored panel |
| Check control responses | [Study host](#check-the-control-trial-first) | `ControlTrial` in Python | Approve the protocol and passing outcome | `control_not_approved` — recheck the recorded controls |
| Ask about a closed panel | [Analyst example](#ask-about-a-closed-study-in-chat) | MCP `study_analysis` or offline JSON | Approve the study and interval | `study_unavailable` — check analyst access and reconnect |
| Check study quotas | Python only | `check_balance` | Choose quotas and tolerances | `shared_source` — supply independent examples |
| Resume a batch | [Python host](#resume-a-synthetic-batch) | `Batch.resume` | Retain approval and job states | `unconfirmed` — check the original receipt with the host |
| Check a job | [Chat or terminal](#check-a-job-after-a-lost-reply) | MCP `job_status` or `examples/job_status.py DIR --json` | Host controls cancellation | `unknown_effect` — reconcile the original request |
| Retry a sample | [Terminal](#retry-the-temporary-job) | `python examples/preview.py --retry-sample` | Retain host job ID and approval | `unconfirmed` — inspect saved evidence |
| Run the sample | Terminal | `python examples/preview.py --run-sample` | Approve one temporary byte count | `writer_busy` — wait for the writer |
| Preview an experiment | Terminal | `python examples/preview.py` | Review the proposed work | `stale_plan` — preview again and review the changes |
| Verify files | Terminal | `verify` | Supply the approved registry and original digest | `stale` — recover the original bytes. For `incomplete`, locate the missing files |

[Contribute to Kinelab](CONTRIBUTING.md) · [Report a security issue](SECURITY.md) · [Apache-2.0](LICENSE)

### Fit one reviewed joint in Python

Run `uv run --locked pytest -q tests/test_motion_pipeline.py -k reopen` for the
synthetic journey. A trusted host supplies the live motion, library, complete
split catalog, byte reader and separate recipe approval to `MotionStudy`.
Use a stable subject ID across sources and group related recordings together.

Call `freeze` with an approved single-frame revision and its quality window.
Keep the JSON plan and each returned checkpoint reference outside the run
directory. Confirm each `advance` separately. Reload the plan and pass the
last reference to resume. If access changes, keep the prior files and review
the source and approval again before starting a new run.

`predict` returns the fitted z coordinate from x on that same frame. Retain
the prediction JSON with its plan, model revision and checkpoint digest.
This demonstrates reproducibility only. It does not evaluate held-out motion,
register a replay or authorize publication.
