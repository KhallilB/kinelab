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

From the root, generate the page and open `workspace.html` in your browser.
Keep it beside the examples. You can use the same optional
[KBUI styles](../../CONTRIBUTING.md#preview-review-questions) as the review page.

```sh
uv run --locked python examples/workspace.py > workspace.html
```

1. Open **Reviews** in **movement**. Choose the question about the stop.
   Visit **Research** and return to **Reviews**. Your choice stays selected.
2. Choose **Download question JSON**. The file lists that question, its
   project and the sample revisions. It grants no access and records no result.
3. Choose **layers** in the project list. Open **Reviews**. You’ll see
   **Loop seam** with no earlier selection. Try **blank** for an empty project.

You can also choose a sample file. Try `movement.toml`. Cancel the switch
and use **Review switch** to reopen it. Only exact copies of the approved
samples can open. An unknown file leaves the current review in place.

The generated page contains all three public samples. With scripts off,
you can read their questions as text. Removing a project from the live
page can’t recall a saved page or a downloaded copy.
