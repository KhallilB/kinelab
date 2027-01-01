"""Inspect one temporary synthetic panel offline or over read-only stdio."""

import argparse
import asyncio
import json
import logging
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from blind_trials import RUNS, STOP, TURN, protocol
from fastapi.testclient import TestClient

from kinelab.analysis import AnalysisPlan, Identification, StudyAnalysis
from kinelab.balance import Quota
from kinelab.controls import ControlGrant, ControlProtocol, ControlTrial
from kinelab.event_list import Diagnostic, DisplayedSample, EventList, ObservedAction, WindowRef
from kinelab.forensics import CuePlan, CueWindow
from kinelab.observed_motion import Action, Timebase
from kinelab.ratings import rating_app
from kinelab.research_actions import StudyGrant, StudyReview, StudySession, serve


def controls(trial):
    assigned = trial.collect()
    app = rating_app(trial.database, assigned)
    origin = "http://127.0.0.1:8000"
    for rater, session in app.state.sessions.items():
        with TestClient(
            app,
            base_url=origin,
            client=("127.0.0.1", 5500),
            headers={"Origin": origin, "Authorization": f"Bearer {session}"},
        ) as client:
            seen = set()
            for answer in assigned.answers_for(rater):
                side = answer.candidate_side
                choice = "left" if side in seen else "right"
                seen.add(side)
                client.post(
                    "/ratings", json={"token": answer.token, "choice": choice}
                ).raise_for_status()


def recording(index):
    metric = Diagnostic(
        metric_id="drift", value=Fraction(index), unit="cm", maximum=Fraction(2)
    )
    action = ObservedAction(
        event_id="lift", action=Action(kind="turn", actor_id="actor"), measurements=(metric,)
    )
    return EventList(
        window=WindowRef(
            project="motion", recording_id=f"clip-{index}", revision="v1", interval_id="reach"
        ),
        source_timebase=Timebase(numerator=1, denominator=30),
        samples=(
            DisplayedSample(
                displayed_sample=8, source_tick=4, seconds=Fraction(2, 15), actions=(action,)
            ),
        ),
    )


def sample(root):
    base = protocol()
    stop = replace(STOP, identity="subject-b")
    scored = replace(
        base,
        plan=replace(base.plan, quotas=(Quota(TURN, 2, 2), Quota(stop, 1, 1))),
        examples=tuple(
            replace(e, stratum=stop) if e.stratum == STOP else e for e in base.examples
        ),
    )
    refs = ("ref-a", "ref-b")
    calibration = replace(
        scored,
        study_id="references",
        baseline_run_id=refs[0],
        candidate_run_id=refs[1],
        examples=tuple(
            replace(e, source_sha256=f"{i:064x}") for i, e in enumerate(scored.examples, 20)
        ),
    )
    stimulus = sha256(b"synthetic reach").hexdigest()
    plan = AnalysisPlan(
        ControlProtocol(calibration, scored, stimulus, 6, 2),
        "identification",
        (TURN.identity, stop.identity),
    )
    grant = ControlGrant(plan.protocol.fingerprint, stimulus, refs, RUNS)
    trial = ControlTrial(root, root / "ratings.sqlite", plan.protocol, lambda: grant)
    controls(trial)
    grant = replace(grant, approved_outcome=trial.review().fingerprint)
    assigned = trial.release()
    rows = []
    for i, rater in enumerate(scored.raters):
        for answer in assigned.answers_for(rater):
            label = answer.example.stratum.identity
            if int(answer.example.source_sha256, 16) in ((2, 5), (3, 6))[i]:
                label = stop.identity if label == TURN.identity else TURN.identity
            rows.append(Identification(rater, answer.token, label))
    rows = tuple(rows)
    analysis = StudyAnalysis(plan, trial)
    export = analysis.preview(identifications=rows)
    analysis.close(approved_export=export, identifications=rows)
    recordings = [recording(int(e.source_sha256, 16)) for e in scored.examples]
    catalog = {events.window: events for events in recordings}
    windows = tuple(
        CueWindow.pin(e.source_sha256, events, tick=4)
        for e, events in zip(scored.examples, recordings, strict=True)
    )
    cue = CuePlan(export, "lift", "drift", "cm", windows)
    approved = StudyGrant(
        "reviewer", plan.protocol.fingerprint, cue.fingerprint, windows[1].window
    )
    return StudyReview(
        analysis,
        rows,
        cue,
        approved,
        lambda: ("analyst", approved),
        lambda: 0,
        catalog.__getitem__,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory() as folder:
        review = sample(Path(folder))
        if args.serve:
            asyncio.run(serve(review))
        else:
            session = StudySession(review)
            panel = session.read({})
            if panel["status"] != "ready":
                print(json.dumps(panel))
                raise SystemExit(1)
            if "citation" not in panel:
                print(json.dumps({"panel": panel}))
                raise SystemExit(0)
            diagnostic = session.read(
                {"turn_ref": panel.pop("turn_ref"), "citation": panel["citation"]}
            )
            if diagnostic["status"] != "ready":
                print(json.dumps(diagnostic))
                raise SystemExit(1)
            diagnostic.pop("turn_ref")
            print(json.dumps({"panel": panel, "diagnostic": diagnostic}))
