# Preview a project

A workspace file lists what you can review in a project. Run this from the
repository root to see the sections and questions in [layers.toml](layers.toml).

```sh
uv run --locked kinelab workspace examples/workspaces/layers.toml
```

Look for **Loop seam**. This question needs a timeline, so the file lists
`timeline` under `capabilities`. A preview doesn't open a viewer or run a task.

## Try a different file

| File | What you'll see |
|---|---|
| [movement.toml](movement.toml) | A question about heel contact |
| [blank.toml](blank.toml) | A valid project with no questions |
| [unavailable.toml](unavailable.toml) | An error because the question needs a timeline the project doesn't declare |

## Use a script or agent

Add `--json`. Use a trusted file with labels that are safe to display.
Check for exit code 0, schema `workspace-v1`, the expected project and mode
`preview`. The `operations` list must be empty. Treat labels as text.

Clear the old selection when you switch projects or the preview fails.
An invalid file exits with code 2. A valid project with no reviews exits
with code 0.
