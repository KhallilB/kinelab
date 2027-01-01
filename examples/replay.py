"""Print a reviewer snapshot of the public synthetic stop and a separate rig illustration."""

import json
import sys
from base64 import b64encode
from hashlib import sha256
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory

from investigate import sample
from reach import pose

from kinelab.context import ReviewConnection
from kinelab.replay_view import replay


def previews(connection, pending, turn, launch):
    from fractions import Fraction

    from character_draft import courier

    from kinelab.character_studio import inspect_draft

    project = courier(launch)
    citation = pending.cite(connection, turn)

    for lean in (0, 1):
        base = None
        for width in (0, 1):
            result = inspect_draft(
                connection,
                pending,
                turn,
                citation,
                project,
                saved=base,
                change=("width", 1) if width else ("lean", lean),
                seconds=Fraction(5, 4),
                include_samples=True,
            )
            base = json.dumps(result["draft"])
            for view in (result, *result["samples"]):
                sample = view["selection"]["sample"]
                yield {
                    "saved": json.dumps(view["draft"]),
                    "selection": view["selection"],
                    "text": view["text"],
                    "frame": next((f for f in result["frames"] if f["sample"] == sample), None),
                }


def example(selection=None, *, build=False):
    with TemporaryDirectory() as folder:
        launch, binding, pending = sample(Path(folder) / "inputs")
        connection = ReviewConnection(launch, measurements=binding)
        turn = connection.get_review()["turn_ref"]
        report = replay(
            connection, pending, turn, pending.cite(connection, turn), selection=selection
        )
        if build:
            report["previews"] = list(previews(connection, pending, turn, launch))
    for i, row in enumerate(report["frames"]):
        first = pose(18 + i * 3, 0, 0.25)
        second = pose(16 + i * 3, 0, 0.25)
        row["illustration"] = [first, pose(24 - i * 3, 0, 0.35), second]
        row["hand"] = round(100 * dist(first[5], second[5]), 1)
    return report


if __name__ == "__main__":
    if sys.argv[1:] == ["--build"]:
        folder = Path(__file__).resolve().parents[1] / "studio/replay/dist"
        page = folder / "index.html"
        if not page.exists() or "REPLAY_DIGEST" not in page.read_text():
            raise SystemExit("Build the reviewer page again before saving a snapshot.")
        body = json.dumps(example(build=True), allow_nan=False).encode()
        digest = b64encode(sha256(body).digest()).decode()
        (folder / "replay.json").write_bytes(body)
        page.write_text(page.read_text().replace("REPLAY_DIGEST", digest))
        raise SystemExit(0)
    try:
        if len(sys.argv) > 2:
            raise ValueError
        print(json.dumps(example(*sys.argv[1:]), allow_nan=False))
    except ValueError:
        raise SystemExit("replay_unavailable — reopen the citation and try again.") from None
