"""Local movement annotations. The trusted host supplies review decisions."""

import csv
import sqlite3
from collections.abc import Callable
from contextlib import closing
from hashlib import sha256
from io import StringIO
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import uuid4

from pydantic import BaseModel, Field, StringConstraints, model_validator

from .films.review import FilmReview
from .motion_reference import MotionReference, VersionedKey
from .observed_motion import LengthUnit, Timebase
from .pairing import Digest, Identifier
from .projects import ProjectSession, Selection
from .workspace import Key

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Status = Literal["pending", "approved", "rejected"]


class _Record(
    BaseModel, frozen=True, strict=True, extra="forbid", revalidate_instances="always"
):
    pass


class Entry(_Record):
    code: Text
    label: Text
    family: Text | None = None


class Taxonomy(_Record):
    project: Key
    version: VersionedKey
    entries: Annotated[tuple[Entry, ...], Field(strict=False, min_length=1)]

    @property
    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len({entry.code for entry in self.entries}) != len(self.entries):
            raise ValueError("duplicate_code")
        return self


def import_taxonomy(project: str, version: str, content: str) -> Taxonomy:
    """Read Code, Family and Entry from CSV. Other columns cannot confer approval."""
    rows = csv.DictReader(StringIO(content.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        headers = rows.fieldnames or []
        if len(set(headers)) != len(headers) or not {"Code", "Family", "Entry"} <= set(headers):
            raise ValueError("invalid_header")
        entries = []
        for row in rows:
            if None in row or None in row.values():
                raise ValueError("invalid_row")
            entries.append(Entry(code=row["Code"], family=row["Family"], label=row["Entry"]))
        return Taxonomy(project=project, version=version, entries=tuple(entries))
    except csv.Error:
        raise ValueError("invalid_csv") from None


class Segment(_Record):
    """The stop tick is exclusive on the starting sample's timeline."""

    subject_id: Identifier | None = None
    start: MotionReference
    stop: int
    taxonomy: VersionedKey
    annotations: VersionedKey
    code: Text

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if self.stop <= self.start.frame:
            raise ValueError("empty_segment")
        return self


class Revision(_Record):
    revision_id: Identifier
    catalog: Digest
    key: Identifier
    number: int
    segment: Segment
    status: Status
    operator: Key


Timeline = tuple[MotionReference, int]


def film_timeline(
    reader: FilmReview,
    source: str,
    sequence: str,
    *,
    skeleton: str,
    units: LengthUnit,
    space: str,
) -> Timeline | None:
    """Use displayed film frames and the host's verified rig and coordinate mapping."""
    film = reader.load(source)
    if film is None or film.events.window.interval_id != sequence:
        return None
    return MotionReference(
        project=reader.project,
        source_id=source,
        sequence_id=sequence,
        revision=film.review_ref,
        skeleton=skeleton,
        units=units,
        space=space,
        frame=0,
        timebase=Timebase(numerator=film.fps.denominator, denominator=film.fps.numerator),
    ), film.frames


class MovementLibrary:
    """The host pins the catalog, supplies a private database and resolves current timelines."""

    def __init__(
        self,
        session: ProjectSession,
        selected: Selection,
        taxonomy: object,
        *,
        db: Path,
        resolve: Callable[[str, str], Timeline | None],
        approved_catalog: Digest,
        resolve_subjects: Callable[[MotionReference, int], frozenset[str]] | None = None,
    ):
        session.current(selected)
        ext = selected.extensions
        if selected.capability != "motion" or ext is None:
            raise PermissionError("unavailable")
        catalog = Taxonomy.model_validate(taxonomy)
        if catalog.project != selected.project or catalog.version != ext.taxonomy:
            raise ValueError("taxonomy_mismatch")
        self._session = session
        self._selected = selected
        self._extensions = ext
        self._entries = {entry.code: entry for entry in catalog.entries}
        if catalog.fingerprint != approved_catalog:
            raise ValueError("catalog_mismatch")
        self._catalog = approved_catalog
        self._resolve = resolve
        self._resolve_subjects = resolve_subjects
        self._db = db
        self._catalog_key = f"{selected.project}/{ext.taxonomy}"
        self._scope = (
            f"{selected.project}/{selected.operator}/{ext.taxonomy}/{ext.annotations}/{ext.rig}"
        )
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS movement_catalogs(scope TEXT PRIMARY KEY, digest TEXT NOT NULL)"
            )
            conn.execute("""CREATE TABLE IF NOT EXISTS movement_history(
                scope TEXT, key TEXT, number INTEGER, record TEXT NOT NULL,
                PRIMARY KEY(scope,key,number))""")
            conn.execute(
                "INSERT OR IGNORE INTO movement_catalogs VALUES(?,?)",
                (self._catalog_key, self._catalog),
            )
            self._check_catalog(conn)

    def _check_catalog(self, conn):
        if conn.execute(
            "SELECT digest FROM movement_catalogs WHERE scope=?", (self._catalog_key,)
        ).fetchone() != (self._catalog,):
            raise ValueError("catalog_mismatch")

    def _current_source(self, item: Segment):
        ref = item.start
        current = self._resolve(ref.source_id, ref.sequence_id)
        if current is None:
            raise ValueError("source_unavailable")
        origin, frames = current
        if (
            origin != ref.model_copy(update={"frame": 0})
            or type(frames) is not int
            or item.stop > frames
        ):
            raise ValueError("source_mismatch")
        if item.subject_id is not None:
            if self._resolve_subjects is None:
                raise ValueError("subject_unavailable")
            subjects = self._resolve_subjects(ref, item.stop)
            if not isinstance(subjects, frozenset) or item.subject_id not in subjects:
                raise ValueError("subject_unavailable")
        self._session.current(self._selected)

    def _read(self, conn, key=None):
        self._check_catalog(conn)
        sql = "SELECT key,number,record FROM movement_history WHERE scope=?"
        args = (self._scope,)
        if key is not None:
            sql += " AND key=?"
            args += (key,)
        for name, number, record in conn.execute(sql + " ORDER BY key,number", args):
            revision = Revision.model_validate_json(record)
            if (
                revision.key != name
                or revision.number != number
                or revision.catalog != self._catalog
                or revision.operator != self._selected.operator
                or revision.segment.start.project != self._selected.project
            ):
                raise ValueError("invalid_history")
            yield revision

    def add(self, key: str, segment: Segment) -> Revision:
        return self._append(key, segment, "pending", None)

    def correct(self, previous: Revision, segment: Segment) -> Revision:
        return self._append(previous.key, segment, "pending", previous)

    def review(self, previous: Revision, decision: Literal["approved", "rejected"]) -> Revision:
        if previous.status != "pending" or decision not in ("approved", "rejected"):
            raise ValueError("invalid_review")
        return self._append(previous.key, previous.segment, decision, previous)

    def _append(
        self, key: str, segment: Segment, status: Status, previous: Revision | None
    ) -> Revision:
        selected = self._session.current(self._selected)
        revision = Revision(
            key=key,
            number=previous.number + 1 if previous else 1,
            revision_id=uuid4().hex,
            catalog=self._catalog,
            segment=segment,
            status=status,
            operator=selected.operator,
        )
        # Frozen nested models can still contain unchecked model_copy updates.
        revision = Revision.model_validate(revision.model_dump(warnings="error"))
        record = revision.model_dump_json()
        item = revision.segment
        ext = self._extensions
        if (
            item.start.project != selected.project
            or item.start.skeleton != ext.rig
            or item.taxonomy != ext.taxonomy
            or item.annotations != ext.annotations
            or item.code not in self._entries
        ):
            raise ValueError("segment_mismatch")
        with closing(sqlite3.connect(self._db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            history = tuple(self._read(conn, key))
            if previous != (history[-1] if history else None):
                raise ValueError("stale_revision")
            self._current_source(item)
            conn.execute(
                "INSERT INTO movement_history VALUES(?,?,?,?)",
                (self._scope, key, revision.number, record),
            )
        return revision

    def history(self, key: str) -> tuple[Revision, ...]:
        self._session.current(self._selected)
        with closing(sqlite3.connect(self._db)) as conn:
            return tuple(self._read(conn, key))

    def search(self, query: str = "", *, status: Status | None = None) -> tuple[Revision, ...]:
        self._session.current(self._selected)
        term = query.casefold()
        matches = []
        with closing(sqlite3.connect(self._db)) as conn:
            current = {rev.key: rev for rev in self._read(conn)}
        for latest in current.values():
            entry = self._entries[latest.segment.code]
            if status is not None and latest.status != status:
                continue
            if any(
                term in field.casefold()
                for field in (entry.code, entry.label, entry.family or "")
            ):
                matches.append(latest)
        return tuple(matches)

    def dataset(self, *, subject_id: Identifier | None = None) -> tuple[Revision, ...]:
        """Omit subject_id for whole sequences. Actor datasets require an exact host ID."""

        def selection():
            return tuple(
                rev
                for rev in self.search(status="approved")
                if rev.segment.subject_id == subject_id
            )

        approved = selection()
        for revision in approved:
            self._current_source(revision.segment)
        if approved != selection():
            raise ValueError("stale_revision")
        return approved
