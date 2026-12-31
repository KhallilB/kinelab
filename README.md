# Kinelab

Did both animation runs include everything you planned to test?

Suppose you planned to check a walk, a turn and a stop. If both runs skip the
stop, their lists still match each other. Kinelab checks each list against
your plan and flags the gap.

## Try it

From the repository root, use [uv](https://docs.astral.sh/uv/getting-started/installation/)
with Python 3.12 or 3.13. The sample files are included.

```sh
cd examples/locomotion-demo
uv run --locked kinelab preflight plan.toml baseline.toml partial.toml
```

You'll see **Coverage blocked**. The new run is missing the stop. The command
exits with code 1 so a script can stop here too.

Try the complete run from the same folder.

```sh
uv run --locked kinelab preflight plan.toml baseline.toml candidate.toml
```

**Coverage matched** means both lists cover all three planned intervals and
agree on the data and scoring method. Kinelab checks what the files say.
It doesn't inspect the animation or tell you which run looks better.

## Where to go next

- [Check your own runs or read the result in a script](examples/locomotion-demo/)
- [Preview a project's review questions](examples/workspaces/)
- [Open the sample comparison in a browser](examples/locomotion-demo/#view-the-report)
- [Find your way around the code](CONTRIBUTING.md)

[Report a security issue](SECURITY.md) · [Apache-2.0](LICENSE)
