# Contributing to Kinelab

Start with the [comparison example](README.md#try-a-comparison). You only need
uv and Python. Run these commands from the repository root.

```sh
uv sync --locked
uv run --locked pytest -q -k identical_omissions
```

## Make a change

Describe the outcome someone would get wrong. Reproduce it with synthetic
data. Test the smallest public behavior that catches it. Extend an existing
case when it already covers the same decision.

- Keep comparison rules in `src/kinelab/pairing.py` and project validation in
  `workspace.py`. The CLI and the example page present those results.
- Use the CLI to test exit codes, output privacy and recovery. Avoid snapshots
  of wording or tests that repeat the comparison algorithm.
- Keep JSON codes and schemas compatible. Document incompatible changes with
  a new version and an example of how to migrate.
- Use synthetic examples only. Keep real data, local paths, logs and credentials
  outside the checkout. Inspect staged content before submitting it.

## Check your work

```sh
uv run --locked ruff format --check
uv run --locked ruff check
uv run --locked pytest -q
```

CI runs the suite against the installed wheel on Python 3.12 and 3.13.
For packaging changes, build and inspect the archives locally too.

```sh
uv build --no-sources
uv run --locked python scripts/check_dist.py dist
```

The inventory check flags unexpected or missing files in the source distribution
and wheel. Review their contents separately. Update the inventory for intentional
package changes. Commit the lockfile with dependency changes.

For browser changes, try the example with and without KBUI. Check narrow screens,
keyboard navigation and the text equivalent. Include what you tested and any
limits in your pull request. Link a public issue if one exists.
