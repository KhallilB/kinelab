# Kinelab

Kinelab checks two animation runs against a test plan. It reports how many
time intervals are missing or extra in each run.

## Try it

The plan lists a walk, a turn and a stop. The original run (baseline)
lists all three in a different order. Kinelab checks the interval names,
so order doesn't matter. The new run (candidate) leaves out the stop.

Start at the repository root with [uv](https://docs.astral.sh/uv/getting-started/installation/)
and Python 3.12 or 3.13.

```sh
cd examples/locomotion-demo
uv run --locked kinelab preflight plan.toml baseline.toml partial.toml
```

Kinelab reports **Coverage blocked** and one missing interval in the candidate.
The command exits with code 1. Compare [the plan](examples/locomotion-demo/plan.toml) with
[the candidate](examples/locomotion-demo/partial.toml) to see which one.

Run the same check with the complete candidate.

```sh
uv run --locked kinelab preflight plan.toml baseline.toml candidate.toml
```

Kinelab reports **Coverage matched** and exits with code 0. Both runs list
all three intervals. Their test group, dataset hash and scoring tool hash
also match the plan.

This check reads the three TOML files. Verify the underlying data and scoring
tool before comparing scores. Kinelab doesn't assess animation quality.

## Where to go next

- [Check your own runs or read the result in a script](examples/locomotion-demo/)
- [Preview a project's review questions](examples/workspaces/)
- [Open the sample comparison in a browser](examples/locomotion-demo/#view-the-report)
- [Find your way around the code](CONTRIBUTING.md)

[Report a security issue](SECURITY.md) · [Apache-2.0](LICENSE)
