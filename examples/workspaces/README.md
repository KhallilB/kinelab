# Preview a project

The workspace command lists the review topics and sections defined in a
project file. It doesn't open a viewer or run a task.

From the repository root, preview [layers.toml](layers.toml).

```sh
uv run --locked kinelab workspace examples/workspaces/layers.toml
```

The preview lists **Loop seam**. This review uses a timeline, which the
file lists under `capabilities`.

## Try a different file

| File | What you'll see |
|---|---|
| [movement.toml](movement.toml) | A review of heel contact |
| [blank.toml](blank.toml) | A valid project with no reviews |
| [unavailable.toml](unavailable.toml) | An error because the review needs a timeline and the project only lists assets |

## Use a script or agent

Add `--json`. Use a trusted file with labels that are safe to display.
Check for exit code 0, schema `workspace-v1`, the expected project and mode
`preview`. The `operations` list must be empty. Treat labels as text.

Clear the previous selection when you switch projects or the preview fails.
An invalid file exits with code 2. A valid project with no reviews exits
with code 0.

## Switch projects offline

Run each preview from the repository root.

```sh
uv run --locked kinelab workspace examples/workspaces/movement.toml --json
uv run --locked kinelab workspace examples/workspaces/layers.toml --json
```

Both projects use the review ID `wrap`. In **movement** it asks about a
sliding foot. In **layers** it means **Loop seam**. Use the new project's
list after each switch. To [ask about a stop in chat](../../README.md#ask-about-a-stop-in-chat),
start a session with the approved launch file.
