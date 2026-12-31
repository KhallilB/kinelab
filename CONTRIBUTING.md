# Contribute to Kinelab

Try [the two sample runs](README.md#try-it) first. For the commands below,
start in the repository root.

```sh
uv sync --locked
uv run --locked pytest -q -k identical_omissions
```

That test catches a gap even when both runs skip the same interval.

## Where to make a change

| I want to change… | Start here |
|---|---|
| Which runs match | [pairing.py](src/kinelab/pairing.py) |
| Which questions a project can show | [workspace.py](src/kinelab/workspace.py) |
| The advice people see after a comparison | [feedback.py](src/kinelab/feedback.py) |
| Commands, exit codes or JSON output | [cli.py](src/kinelab/cli.py) |
| The browser example | [report.py](examples/report.py) |
| Which files ship | [check_dist.py](scripts/check_dist.py) |

## Add a feature

Start with a small example of what someone could get wrong. See the
[comparison tests](tests/test_pairing.py) for examples. Extend an existing
case when it covers the same decision. Check the result people rely on,
such as a blocked comparison or an exit code.

Keep each rule in one place. For example, the terminal and browser both call
`compare()` for the result and `next_step()` for advice.

For a new task, start with one module in `src/kinelab/`, a matching test file
and a small example in `examples/`. Put instructions beside the example.
Add new package files to the archive check. If a file format must change,
give it a new version and show how to migrate. Keep existing JSON codes stable.

## Before you submit

```sh
uv run --locked ruff format --check
uv run --locked ruff check
uv run --locked pytest -q
```

CI tests the installed package on Python 3.12 and 3.13. If you changed what
ships, inspect the source archive and wheel too.

```sh
uv build --no-sources
uv run --locked python scripts/check_dist.py dist
```

- For browser changes, check a narrow screen, keyboard navigation and the text
  version. Try the page with and without KBUI.
- Use synthetic examples. Check staged files for private paths, data, logs
  and credentials. Include `uv.lock` when dependencies change.
- Explain what changed, how you checked it and what you couldn't verify.
  Link a public issue if one exists.
