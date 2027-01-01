"""Try another synthetic export in a temporary reopened review."""

import argparse
import asyncio
import json
import logging
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from decision import PROFILE, ROOT, _sample
from review_measurements import LAUNCH

from kinelab.admission import Policy, Source
from kinelab.reopen import _Comparison
from kinelab.repeat import Repeat
from kinelab.review_mcp import _serve


def sample(root, case):
    original = _sample(copytree(ROOT, root), False, "movement", "Delay")["preview"]
    launch = root / "launch.toml"
    launch.write_text(
        LAUNCH.format(revision="timing-v1")
        .replace('["delay", "arrival"]', "[]")
        .replace('["coverage", "delay", "arrival"]', '["coverage"]')
        .replace("How did the timings change?", "Can we reuse the timing comparison?")
    )
    reference = _Comparison(launch, None).result()["reference"]
    reopened = _Comparison(launch, reference)
    data = (root / "stop-02-export").read_bytes().replace(b"arrival,0,120", b"arrival,0,135")
    if case == "missing":
        data = data.replace(b"stop,arrival,0,135.0,s\n", b"")
    (root / "stop-03-export").write_bytes(data)
    files = {run: root / f"{run}-export" for run in ("stop-01", "stop-02", "stop-03")}
    profiles = {"profile": PROFILE}
    mapping = "profile"
    if case == "clock":
        mapping = "revised"
        profiles[mapping] = PROFILE.replace(b"denominator = 1", b"denominator = 2")

    def read(name):
        return profiles[name] if name in profiles else files[name].read_bytes()

    people = frozenset({"demo"})
    policy = Policy(
        "demo-v1",
        people,
        tuple(
            Source(
                name, sha256(read(name)).hexdigest(), frozenset({"preview"}), people, "demo", ()
            )
            for name in (*files, *profiles)
        ),
    )
    candidate = original.choices.candidate.model_copy(
        update={
            "source_id": "stop-03",
            "mapping_id": mapping,
            "source_sha256": sha256(data).hexdigest(),
        }
    )
    return Repeat(reopened, reference, original, candidate, policy, lambda: policy, read)


def show(result):
    print(json.dumps(result, indent=2))


def confirm(result):
    show(result)
    return input("Save this separate comparison here? [y/N] ") == "y"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    case = parser.add_mutually_exclusive_group()
    case.add_argument("--clock", action="store_true")
    case.add_argument("--missing", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true")
    mode.add_argument("--json", action="store_true")
    mode.add_argument("--save", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory() as folder:
        repeat = sample(
            Path(folder) / "session",
            "clock" if args.clock else "missing" if args.missing else "complete",
        )
        connection = repeat.connection
        if args.serve:
            asyncio.run(_serve(connection, repeat=repeat))
        elif args.save:
            path = repeat.save(Path.cwd(), confirm)
            print(f"Saved {path.name}" if path else "No comparison saved.")
        else:
            show(repeat.preview(connection, turn_ref=connection.get_review()["turn_ref"]))
