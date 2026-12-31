# Kinelab

Kinelab is a local toolkit for motion and animation research. It helps
animators, developers and researchers agree on what to review and check
what their tests covered.

For example, an animator spots a foot sliding as a character stops. The team
can list foot contact as a review topic and check that both test runs include
the stop. They still inspect the movement in their own animation viewer.

## What you can do today

- [Preview a project](examples/workspaces/). See which reviews it lists,
  such as heel contact or the point where an animation loops.
- [Check test coverage](examples/locomotion-demo/). Compare each run with
  the plan. See how many intervals are missing or extra and whether the
  recorded test group, dataset or scoring tool changed.
- [Open a sample report](examples/locomotion-demo/#view-the-report).
  See how the results change when you restore a missing interval.
- **Use a script or AI agent.** Add `--json` to `kinelab workspace` or
  `kinelab preflight` to get the same results in a format tools can read.

## Try it

Start at the repository root with [uv](https://docs.astral.sh/uv/getting-started/installation/)
and Python 3.12 or 3.13. Preview the sample project's review topics.

```sh
uv run --locked kinelab workspace examples/workspaces/movement.toml
```

The preview lists **Heel contact**. It reads the project file without
opening an animation or running a test.

Now check a sample plan that lists a walk, a turn and a stop. The original
run (baseline) lists all three in a different order. Kinelab checks the
interval names, so order doesn't matter. The new run (candidate) leaves out the stop.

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

The command compares the values in three TOML files. Verify the source
data and scoring tool before comparing scores.

[Contribute to Kinelab](CONTRIBUTING.md) · [Report a security issue](SECURITY.md) · [Apache-2.0](LICENSE)
