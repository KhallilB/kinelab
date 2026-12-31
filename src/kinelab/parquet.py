"""Read an ordered set of approved local Parquet files."""

import csv
import tomllib
from decimal import Decimal
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from .mapping import MappedTable, MappingError, MappingProfile, replay_mapping

_INTEGER = {
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "BIGINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
}


def replay_parquet(
    profile: bytes,
    approved_parts: tuple[bytes, ...],
    *,
    expected_sha256: str,
    expected_parts: tuple[str, ...],
) -> MappedTable:
    """Supply independently approved profile and ordered part digests."""
    if (
        type(approved_parts) is not tuple
        or not approved_parts
        or any(type(part) is not bytes for part in approved_parts)
    ):
        raise MappingError("invalid_request")
    if tuple(sha256(data).hexdigest() for data in approved_parts) != expected_parts:
        raise MappingError("stale_input")
    if sha256(profile).hexdigest() != expected_sha256:
        raise MappingError("stale_mapping")
    try:
        mapping = MappingProfile.model_validate(tomllib.loads(profile.decode()))
    except (ValueError, RecursionError):
        raise MappingError("invalid_mapping") from None

    try:
        import duckdb
    except ImportError:
        raise MappingError("parquet_unavailable") from None

    output = StringIO(newline="")
    writer = csv.writer(output)
    columns = mapping.columns
    header = list(columns.model_dump().values())
    writer.writerow(header)
    config = {
        "autoload_known_extensions": False,
        "autoinstall_known_extensions": False,
        "allow_community_extensions": False,
        "allow_unsigned_extensions": False,
    }
    try:
        with TemporaryDirectory() as root, duckdb.connect(config=config) as db:
            paths = [str(Path(root) / f"{i}.parquet") for i in range(len(approved_parts))]
            db.execute("SET allowed_paths = ?", [paths])
            db.execute("SET enable_external_access = false")
            for path, data in zip(paths, approved_parts, strict=True):
                Path(path).write_bytes(data)
                _write_part(db, path, columns, header, writer)
    except (duckdb.Error, OSError, UnicodeError):
        raise MappingError("invalid_parquet") from None
    return replay_mapping(profile, output.getvalue().encode(), expected_sha256=expected_sha256)


def _write_part(db, path, columns, header, writer):
    # Check physical names before DuckDB can disambiguate duplicate columns.
    names = db.execute("SELECT name FROM parquet_schema(?)", [path]).fetchall()[1:]
    if sorted(name for (name,) in names) != sorted(header):
        raise MappingError("schema_changed", 1)
    cursor = db.execute("SELECT * FROM read_parquet(?, hive_partitioning=false)", [path])
    names_in_order = []
    for name, dtype, *_ in cursor.description:
        kind = str(dtype)
        if (
            kind != "VARCHAR"
            and not (name in (columns.tick, columns.value) and kind in _INTEGER)
            and not (name == columns.value and kind.startswith("DECIMAL("))
        ):
            raise MappingError("incompatible_type")
        names_in_order.append(name)
    order = [names_in_order.index(name) for name in header]
    rows = cursor.fetchmany()
    if not rows:
        raise MappingError("missing_record")
    while rows:
        for row in rows:
            writer.writerow(
                format(row[i], "f") if isinstance(row[i], Decimal) else row[i] for i in order
            )
        rows = cursor.fetchmany()
