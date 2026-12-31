# Compare two travel measurements

You can compare a locomotion export in centimetres and a robot export
in metres. Both contain synthetic measurements. Use an installed
`kinelab` from the root of a clean checkout. No extras are required.

## Check the robot units

Try the deliberately conflicting profile.

```sh
kinelab ingest examples/exports/robot.csv --project robot \
  --profile examples/exports/robot-conflict.toml --mapping conflict \
  --policy examples/exports/robot.json --source measurements --split demo
```

Expect exit 2. Repeat with `--json` for `unit_mismatch` on row 2.
The CSV says metres. The conflicting profile expects centimetres.
Nothing was saved. Leave the CSV alone and select the approved metre
profile below.

## Compare the saved rows

```sh
kinelab ingest examples/exports/robot.csv --project robot \
  --profile examples/exports/robot.toml --mapping profile \
  --policy examples/exports/robot.json --source measurements --split demo

kinelab ingest examples/exports/locomotion.csv --project locomotion \
  --profile examples/exports/locomotion.toml --mapping profile \
  --policy examples/exports/locomotion.json --source measurements --split demo
```

Check both previews. Each has two rows. Repeat each command with
`--apply` followed by the digest from that preview to save it.
Open the new JSON receipts in `.imports-robot` and `.imports-locomotion`.
Compare the `measurement` fields under `rows`.

| Interval | Measure | Time in seconds | Distance in metres |
|---|---|---|---|
| 001 | travel | 1/20 | 3/4 |
| 001 | travel | 1/10 | 5/4 |

The values match after conversion. This says nothing about motion quality.
Run `kinelab workspace examples/exports/robot-workspace.toml --json`
to see the robot question for `wrap`. Switching to
`examples/workspaces/layers.toml` changes that question to Loop seam.
Neither preview grants operations.
