# Try one temporary review connection

You can read the [synthetic stop review](verified-run/review.toml)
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
| Call `get_review` | The selected question was `stop`. Evidence was incomplete at frame 8. |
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
