# Check two runs against a plan

Run the check from this folder. Each TOML file lists time intervals and
identifies the test group, dataset and scoring tool. Use files you trust.

| File | What goes in it |
|---|---|
| [plan.toml](plan.toml) | What you decided to test before either run |
| [baseline.toml](baseline.toml) | The intervals the original run recorded |
| [candidate.toml](candidate.toml) | The intervals the new run recorded |

Keep the plan fixed. Export each run's intervals separately. If both
runs omit the stop, Kinelab counts one missing interval in each run.

```sh
uv run --locked kinelab preflight plan.toml baseline.toml candidate.toml --json
```

## Use your own files

Keep real data outside the repository. Pass the paths in the same order.
Each file needs these five fields and no others.

| Field | What to enter |
|---|---|
| `schema` | `"coverage-v1"` |
| `split` | A name for the group of examples you tested |
| `windows` | One or more unique interval names, such as `["walk", "turn", "stop"]` |
| `dataset_sha256` | The SHA-256 hash of the input data, including interval boundaries and timing |
| `evaluator_sha256` | The SHA-256 hash of the code or tool that scores the run |

Use 64 lowercase hexadecimal digits for each hash. For group and interval names,
start with an ASCII letter or digit. After that you can also use `.`, `_`, `:`
and `-`. Letter case matters. Interval order doesn't.

## Read the result

| Exit code | JSON status | What to do |
|---|---|---|
| 0 | `matched` | Verify the actual files before comparing scores. |
| 1 | `blocked` | Check each run for missing or extra intervals and changed fields. Restore missing data or rerun the affected test. |
| 2 | `invalid` | Fix the named input. For command syntax errors, read stderr. |

In a script, check both the exit code and the JSON status. Stop if either is
missing, unfamiliar or inconsistent. Results omit paths and interval names.
Try [partial.toml](partial.toml) as the candidate. The result shows
`candidate.missing` is 1. Compare the interval names in the candidate
and the plan to find the missing stop.

## View the report

Run this from the **repository root** and open `report.html` in a browser.
It shows the incomplete and complete samples side by side on wide screens.

```sh
uv run --locked python examples/report.py > report.html
```

The report works offline without JavaScript. For optional [KBUI](https://github.com/KhallilB/kbui)
styles, run this once from the same directory and refresh the page.

```sh
npm install --no-save --package-lock=false --ignore-scripts @kb.ui/css@0.17.0
```

The page reads the stylesheet from disk. Keep its MIT license if you share it.
