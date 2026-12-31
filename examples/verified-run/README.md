# Verify a sample stop

You can check three synthetic records against one plan. Each record has its
own inventory and output. The original and the candidate both list a stop.

The alternate record deliberately labels the stop as a turn in both files.
Its bytes match its receipt, but its coverage differs from the plan. This is
a planted error. The source contains no measured turn.

From the repository root, compare the alternate inventory with the plan.

```sh
cd examples/verified-run
uv run --locked kinelab preflight plan.toml inventory.toml alternate.toml
```

Expect one missing and one extra interval. Replace `alternate.toml` with
`candidate.toml` to see matching coverage. These checks say nothing about
which motion looks better.
