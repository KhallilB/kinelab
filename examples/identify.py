"""Single participant, disposable synthetic practice. Anyone on this machine can answer."""

import json
import secrets
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

import uvicorn
from blind_host import local_only
from blind_trials import RATERS, RUNS
from fastapi import FastAPI, HTTPException, Request
from reach import pose

from kinelab.analysis import Identification
from kinelab.assignments import AssignmentProtocol, assign_trials
from kinelab.balance import Example, Quota, Stratum, StudyPlan
from kinelab.publication import PublicationError, _publish
from kinelab.receipt import _reject_duplicate_fields

LABELS = ("Ash", "Birch", "Cedar", "Elm", "Maple", "Oak")
RATER = RATERS[0]


def pair(label, variation=0):
    depth = 0.14 + LABELS.index(label) * 0.095 + variation * 0.018
    reach = [pose(frame, 0, depth) for frame in range(60)]
    dip = []
    for frame in range(60):
        points = pose(frame, 0, 0.83 - depth)
        height = points[0][1] - reach[0][0][1]
        points[3:9] = [(x, y + height, z) for x, y, z in reach[0][3:9]]
        dip.append(points)
    return {"left": reach, "right": dip, "fps": 30}


def protocol():
    cells = [Stratum("lead", "reach-dip", label) for label in LABELS]
    plan = StudyPlan(tuple(Quota(cell, 1, 1) for cell in cells), 1, 0, 0, "exact")
    examples = []
    for cell in cells:
        for group, variation in (("study", 1), ("control", -1)):
            data = json.dumps(pair(cell.identity, variation)).encode()
            examples.append(Example(cell, group, sha256(data).hexdigest(), 1, group))
    return AssignmentProtocol("reach-dip", plan, tuple(examples), RATERS, 73, *RUNS)


# Pin the six labels and all 18 reference and scored motions at micrometre precision.
SAMPLE = "63e7d79ae22a133fdebba209b43ec55874a40d736b2563284623a955d9ca53a4"


def sample_digest():
    motions = []
    for name in LABELS:
        for variation in (0, 1, -1):
            clip = pair(name, variation)
            if set(clip) != {"left", "right", "fps"} or clip["fps"] != 30:
                raise ValueError("roster_mismatch")
            for side in ("left", "right"):
                motions.append(
                    [
                        [[round(x * 1e6) for x in point] for point in frame]
                        for frame in clip[side]
                    ]
                )
    return sha256(json.dumps([LABELS, motions]).encode()).hexdigest()


def launch(root, design):
    if sample_digest() != SAMPLE or design != protocol() or RATER != RATERS[0]:
        raise ValueError("roster_mismatch")
    seed = root / "order"
    if not seed.exists():
        _publish(seed, secrets.token_hex(16).encode(), conflict="duplicate")
    assigned = replace(design, seed=int(seed.read_bytes(), 16))
    return assign_trials(
        root, assigned, approved_sha256=assigned.protocol_sha256, receipt_ids=RUNS
    )


def responses(root, assigned):
    rows = []
    for item in assigned.trials_for(RATER):
        path = root / item["token"]
        if not path.exists():
            break
        row = Identification(**json.loads(path.read_bytes()))
        if row.rater != RATER or row.token != item["token"] or row.label not in (*LABELS, None):
            raise ValueError("invalid_response")
        rows.append(row)
    return rows


def demo(root, static):
    if not (static / "index.html").is_file():
        raise SystemExit("Build studio/roster before starting.")
    assigned = launch(root, protocol())
    answers = assigned.answers_for(RATER)
    labels = list(LABELS)
    Random(answers[0].token).shuffle(labels)
    app = FastAPI(openapi_url=None)
    local_only(app, static, 8017)

    @app.post("/identify")
    async def identify(request: Request):
        try:
            body = json.loads(await request.body(), object_pairs_hook=_reject_duplicate_fields)
        except (ValueError, RecursionError):
            raise HTTPException(422) from None
        count = len(responses(root, assigned))
        if count == len(answers):
            if body != {}:
                raise HTTPException(409)
            return {"count": count, "token": None}
        practice = not (root / "practice").exists()
        answer = answers[count]
        token = "practice" if practice else answer.token
        reference = None
        if practice and isinstance(body, dict) and set(body) == {"reference"}:
            if body["reference"] not in LABELS:
                raise HTTPException(422)
            reference = body["reference"]
        if body == {} or reference:
            order = labels[count % 6 :] + labels[: count % 6]
            motion = (
                pair(reference or order[0])
                if practice
                else pair(
                    answer.example.stratum.identity,
                    1 if answer.example.group == "study" else -1,
                )
            )
            if (
                not practice
                and sha256(json.dumps(motion).encode()).hexdigest()
                != answer.example.source_sha256
            ):
                raise HTTPException(409)
            return {"token": token, "count": count, "labels": order, "pair": motion}
        if (
            not isinstance(body, dict)
            or set(body) != {"token", "choice"}
            or body["choice"] not in (*LABELS, None)
        ):
            raise HTTPException(422)
        if body["token"] != token:
            raise HTTPException(409)
        vote = Identification(RATER, token, body["choice"])
        try:
            _publish(
                root / token,
                b"done" if practice else json.dumps(asdict(vote)).encode(),
                conflict="duplicate",
            )
        except PublicationError:
            raise HTTPException(409) from None
        return body

    return app


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        site = Path(__file__).resolve().parents[1] / "studio" / "roster" / "dist"
        uvicorn.run(demo(Path(root), site), host="127.0.0.1", port=8017, proxy_headers=False)
