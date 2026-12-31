# Kinelab

Check that two animation runs cover every interval you planned before comparing
scores. If both runs skip the same turn, comparing their lists alone misses the
gap. Kinelab checks each list against your original plan.

This early version checks declarations and previews project files. It doesn't
read motion data, verify file contents, score quality or run an agent service.

## Try a comparison

From a clone with [uv](https://docs.astral.sh/uv/getting-started/installation/)
and Python 3.12 or 3.13, run the synthetic example.

```sh
d=examples/locomotion-demo
uv run --locked kinelab preflight "$d/plan.toml" "$d/baseline.toml" "$d/candidate.toml"
```

You should see **Coverage matched · 3 planned windows**. A window is a named
interval in an animation. Now try a candidate that missed one.

```sh
uv run --locked kinelab preflight "$d/plan.toml" "$d/baseline.toml" "$d/partial.toml" --json
```

This exits with code 1 and reports one missing candidate window. No inputs
change. Recover the original interval or rerun the incomplete experiment.
Keep the plan fixed.

| Exit | Status | What to do |
|---|---|---|
| 0 | `matched` | Verify the source files before comparing scores. |
| 1 | `blocked` | Check missing or extra windows and changed fields. |
| 2 | `invalid` | Repair the named input. For command syntax errors, read stderr. |

For automation, check both the exit code and JSON status. Stop on missing,
unrecognized or inconsistent output. Coverage results omit file paths and window IDs.

## Check your own runs

Use three trusted TOML files like the [sample plan](examples/locomotion-demo/plan.toml).
Save the plan first. Export each run's actual windows separately. Never substitute
the plan for an observation.

- Set `schema` to `coverage-v1`. Extra fields are invalid.
- Use `split` for the cohort and `windows` for a nonempty list of unique interval
  IDs. Order doesn't matter. Start each name with an ASCII letter or digit.
  Continue with letters, digits, dots, underscores, colons or hyphens. Case matters.
- Use 64 lowercase hexadecimal digits for each of `dataset_sha256` and
  `evaluator_sha256`. Include boundaries and timing in the dataset you fingerprint.

## Preview a project

```sh
uv run --locked kinelab workspace examples/workspaces/layers.toml --json
```

The preview lists available sections and questions, including “Loop seam”.
Labels come from the file. Treat them as display text. A preview grants no access
and its operations list is empty. The [blank project](examples/workspaces/blank.toml)
has no questions. An [unavailable review](examples/workspaces/unavailable.toml)
requires a missing capability and exits with code 2.

## View the example in a browser

```sh
uv run --locked python examples/report.py > report.html
```

Open `report.html` locally to compare the incomplete and complete examples.
The page works without JavaScript. For [KBUI](https://github.com/KhallilB/kbui)
styling, run `npm install --no-save --package-lock=false --ignore-scripts @kb.ui/css@0.17.0`
in the repository root and refresh. The stylesheet loads from local disk.
Keep its MIT license if you redistribute it.

[Contributing](CONTRIBUTING.md) · [Report a vulnerability](SECURITY.md) ·
[Apache-2.0](LICENSE)
