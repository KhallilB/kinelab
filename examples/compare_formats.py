"""Compare two synthetic encodings of the same distance observation."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from kinelab.mapping import replay_mapping
from kinelab.parquet import replay_parquet

PROFILE = "43062fb044cbc66b282a3c5a2c22dbb1c98305f4fe331859d5b72585b2f16c68"


def sample():
    import duckdb

    with TemporaryDirectory() as folder, duckdb.connect() as db:
        path = Path(folder) / "distance.parquet"
        db.execute(
            "COPY (SELECT '001' AS clip, 'stride' AS measure, 3 AS frame, "
            "75 AS distance, 'cm' AS units) TO ? (FORMAT PARQUET)",
            [str(path)],
        )
        return path.read_bytes()


if __name__ == "__main__":
    source = Path(__file__).parent / "csv-preview"
    profile = (source / "distance.toml").read_bytes()
    csv = replay_mapping(
        profile, (source / "distance.csv").read_bytes(), expected_sha256=PROFILE
    )
    data = sample()
    parquet = replay_parquet(
        profile, (data,), expected_sha256=PROFILE, expected_parts=(sha256(data).hexdigest(),)
    )
    if parquet != csv:
        raise SystemExit("The imports differ. Check the sample and its mapping.")
    (row,) = parquet.rows
    print(
        f"CSV and Parquet agree. Clip {row.interval_id} at {row.seconds} s "
        f"measured {row.value} {row.unit}."
    )
