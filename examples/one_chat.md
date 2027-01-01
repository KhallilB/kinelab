# Follow one stop in chat

Ask about the stop, check a character setting, look at an independent
study and read the reviewer’s reason in one conversation. You can ask
in any order. Keep the same connection open. You don’t need a viewer.

## Questions to try

- What changed at the stop? Show me the source and its units.
- Did the character setting still apply at the reach? How far did the
  head move into it? Compare that with the previous frame.
- Why was the model held back? Recheck one validation result. Can it
  explain this stop?
- What did the reviewer decide? What reason did they give?
- Go back to the original measurement. What’s missing a frame later?

The client starts with `answer_review`. It carries the returned
`turn_ref` into `inspect_character`, `model_comparison` or
`cite_moment`. For a single pose it passes the returned `draft_ref` and
a listed sample. For the study it can ask for the validation view.
`get_decision` takes no arguments. Use the reviewer's words as evidence
of their choice only.

If a tool is absent or refuses a read, explain which question is still
open. Ask the host to check access. Don't infer a decision or quote
an earlier answer as current. Continue with the available checks.

## Prepare the synthetic example

Use a checkout with Python 3.12 or 3.13. These commands make a private
temporary directory and train two small synthetic models once. The
server only reads the results.

```sh
uv sync --locked --extra mcp --extra analysis
py="$PWD/.venv/bin/python"
examples="$PWD/examples"
work=$(mktemp -d)
cd "$work"
"$py" "$examples/character_draft.py" --lean 1 --seconds 5/4 --save draft.json
draft=$(shasum -a 256 draft.json | cut -d ' ' -f1)
model=$("$py" "$examples/model_chat.py" --prepare study.json)
"$py" -m json.tool study.json
```

Check the draft and study before approving either. If you want to save
the example decision, review it before sharing it with the client.

```sh
note=$("$py" "$examples/investigate.py" --save inconclusive --reason 'Review is incomplete.')
"$py" "$examples/investigate.py" --reopen "$note"
```

## Connect once

Only share a note you approve. Start the temporary stdio server from
the same directory. Expand paths and variables in the host settings.
Keep them out of the chat.

```sh
"$py" "$examples/investigate.py" --share "$note"
"$py" "$examples/investigate.py" --serve \
  --draft "$work/draft.json" "$draft" --model "$work/study.json" "$model" \
  --decision "$note"
```

You can also add `--variations` with the approved draft. Ask “Which
change reduces travel?” Then ask “Compare the head movement with my
draft.” [Check the alternatives offline](../README.md#ask-for-a-smaller-or-larger-movement)
using the same draft and digest.

Each flag is optional. To keep the note private, skip `--share` and
omit `--decision` with its value. To stop sharing, run the following
command from the same directory with the same variables.

```sh
"$py" "$examples/investigate.py" --revoke "$note"
```

The saved note stays on disk. Revoking access stops future reads.
A new approval needs a fresh connection. Revocation
can't retract text already sent to your client. Replacing either
file ends its approval for this connection. Check that file again
before starting another session. The other checks remain available.
