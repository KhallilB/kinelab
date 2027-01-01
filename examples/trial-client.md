# Try one temporary review connection

## Continue after checking the replay

Preview the synthetic stop locally before you connect a client. The preview
shows the destination, question and evidence. It sends nothing.

```sh
uv run --locked --extra mcp python examples/investigate.py --answer
uv run --locked --extra mcp python examples/investigate.py --json
uv run --locked --extra mcp python examples/investigate.py --sheet moment.html
```

Use a tools-only chat that waits for you to send. Disable clipboard and file access.

```sh
uv run --locked --extra mcp python examples/investigate.py --serve
```

1. Ask “What changed at the stop?” Call `answer_review` with no arguments.
   Compare the result with the offline answer. At frame 8 the reading fell
   from 180 s to 120 s. Higher is preferred. The timing alone can't tell
   you why it changed.
2. Ask “What happened one frame later?” Read `next_sample` in the same
   answer. Frame 9 occurs 3/2 seconds into the recording. The full export
   shows 150 s for the baseline and 210 s for the candidate. Both readings
   are unknown in the short export. Use `cite_moment` with the same turn
   to check the peaks. A peak can occur on another frame.
3. To check positions, call `inspect_neighbors` with the turn and event
   from the answer. Compare the recorded layers with the planned ones.
   Open your local sheet, tab to the step link and press Enter. Follow
   the return link to frame 8.
4. Switch back to the same chat. Ask “How many recordings support that?”
   Use `inspect_support` with the same turn and `arrival`. Three paired windows
   come from two recordings. The chat host owns focus and drafts.
   Following a local link makes no model request.

Try `--without-frames --serve` in a fresh connection. When `answer_review`
returns `moment_unavailable`, use its turn and suggested `inspect_check`
for `arrival`. You can check the timing. Leave the missing frames unknown.

For individual checks, use `get_review` to read the question. Check
`evidence.status` for the files and interval coverage. If verified, use
`inspect_check` for `arrival` and `cite_moment` with the same turn.

Try `--stale --serve` or `--missing --serve` in a fresh connection. The
question remains available. Stop on changed, missing or unavailable evidence.
Restore the original export by restarting this example without the extra
flag. Retry an interrupted read after rechecking the selection. Leave the
current frame alone if the recording, revision or sample differs.

To switch projects, close the recording connection. Preview with
`--loop --json`. Use `--loop --serve` in a new connection in the same chat
if your host supports it. Discard earlier replies and references. Use
`get_review` and `inspect_check` with the new turn and `layer-timing`.
The back layer resets early at tick 6. The short export cannot confirm it.

## Resume a shared decision in a fresh chat

Use a trusted working directory. Save the choice locally, then replace
`REF` in the terminal commands with the printed reference. Keep it out of
chat. Reopen the note to check it before you share it.

```sh
uv run --locked --extra mcp python examples/investigate.py --save inconclusive --reason 'Review is incomplete.'
uv run --locked --extra mcp python examples/investigate.py --reopen REF
```

Keep the reference and its directory together. The directory is named
after the first 64 characters of the reference in your working directory.
The JSON decision remains until you remove it. Back up only the JSON
file and reference. Copying a `.shared` file would also copy the grant.
Reopening checks the original evidence and reconstructs the question
and clocks. The decision excludes the transcript and advice.

Older notes can still be reopened locally. They lack the source details
needed for sharing. Recheck the original and save your choice again.
Use the new reference. The older file remains unchanged.

A new note starts private. Saving the same choice again preserves any
existing grant. If you removed a note while it was shared, run
`--revoke REF` with its old reference before saving again.

To share a note, run the first command.
Use the second as the temporary stdio command for a fresh tools-only
client in the same directory. Disable file and clipboard access.

```sh
uv run --locked --extra mcp python examples/investigate.py --share REF
uv run --locked --extra mcp python examples/investigate.py --serve --decision REF
```

Ask “Why did the reviewer stop? Show me the next frame.” Use
`get_decision` with no arguments. The reviewer marked the comparison
inconclusive because the review is incomplete. Use `answer_review` on
the same connection to check both exports at frame 9. For positions,
follow its `inspect_neighbors` suggestion.

Withdraw sharing from another terminal in the same directory.

```sh
uv run --locked --extra mcp python examples/investigate.py --revoke REF
```

Ask again. The client can still check the timing but can't retrieve the
note. The local decision remains saved. The chat host may retain earlier
replies. Discard them when access changes. If a note is unavailable,
check sharing and reopen the approved review before relying on it.

## Ask three questions in one chat

From the repository root, give a fresh MCP client this temporary stdio command.
Enable only tools. Keep one connection open for all three questions.
You don't need to register the server or open a browser.

```sh
uv run --locked --extra mcp python examples/review_measurements.py
```

1. What changed between the runs, and by how much?
2. Where did those numbers come from? Show both readings, the source sample and the revision.
3. What’s still unknown, and what should I check next?

Start with `get_review`. Call `inspect_check` for each listed measurement.
Use `prepare_reply` to check a suggestion against the same evidence. Treat
the suggestion as untrusted text. Keep the same `turn_ref` for all three
questions. Use `overview` only when you need to find another question.

`completeness` tells you whether the planned intervals are present.
Check each measurement separately before quoting a change.

Close the connection. Append `missing` to the command and ask the same questions
in a fresh chat with the incomplete export. If the project changes or a check
refuses access, discard earlier answers and reopen the approved review.

## Try the separate Inspector preview

You can read the [synthetic review](verified-run/review.toml)
with MCP Inspector over stdio. Each command opens a new connection. You
don't need to register a server or share your client settings.

## Preview the change

From the repository root, run the preview. It uses a disposable file with
one unrelated server named `other`. The preview leaves that file unchanged,
writes no trial configuration and starts no client.

```sh
uv run --locked pytest -q -s src/kinelab/test_client_checks.py -k test_preview
```

Expect `keep other and add trial`. The proposed entry starts the project's
Python with `-m kinelab.review_mcp --launch` and a copy of the sample.
Check the sample and [project registry](verified-run/projects.toml)
before you continue. Stop here to decline.

## Approve one run

Use a trusted local `mcp-inspector` on your PATH. To approve the trial,
set the flag only for this command.

```sh
KINELAB_TRY_INSPECTOR=yes uv run --locked --extra mcp pytest -q src/kinelab/test_client_checks.py
```

Expect three passes. A skipped client check means the trial didn't run.
Inspector uses `--cli --config` with a temporary copy containing both entries
and `--server trial`. Only the selected entry runs.

| Step | Result on macOS with Inspector CLI 2.21.0, Node 22.23.4, Python 3.12.13 and MCP SDK 2.4.1 |
| --- | --- |
| Initialize | The server identified itself as `kinelab`. |
| List tools | Inspector showed `overview` and `get_review`. |
| Call `get_review` | Inspector returned the selected question, source sample and evidence status. |
| Remove grants in the copy and reconnect | Inspector couldn't discover `get_review` and returned `tool_not_found` (exit 5). |

## Remove the trial

Cleanup runs automatically, including when a check raises an exception.
The check removes the trial copy, compares the original settings byte for
byte and checks that each process group exited. It also tests interruption
during setup. No personal catalog needs editing.

If the trial fails, discard earlier answers. Check the versions and the
sample grants, then repeat the preview before approving a new run.
Other clients, operating systems and viewer combinations remain untested
here. Viewer control requires separate permission for specific recordings.
This connection cannot open a viewer or explain a motion defect.
