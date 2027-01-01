from dataclasses import replace
from fractions import Fraction
from runpy import run_path

import pytest

pytest.importorskip("fastapi")
from kinelab.analysis import Identification
from kinelab.event_list import Diagnostic, DisplayedSample, EventList, ObservedAction, WindowRef
from kinelab.forensics import CuePlan, CueWindow, compare_cue
from kinelab.observed_motion import Action, Timebase

tools = run_path("src/kinelab/test_analysis.py")
study = tools["study"]


def events(index):
    return EventList(
        window=WindowRef(
            project="motion", recording_id=f"clip-{index}", revision="v1", interval_id="reach"
        ),
        source_timebase=Timebase(numerator=1, denominator=30),
        samples=(
            DisplayedSample(
                displayed_sample=8,
                source_tick=4,
                seconds=Fraction(2, 15),
                actions=(
                    ObservedAction(
                        event_id="lift",
                        action=Action(kind="turn", actor_id="actor"),
                        measurements=(
                            Diagnostic(
                                metric_id="drift",
                                value=Fraction(9 if index == 1 else 1),
                                unit="cm",
                                maximum=Fraction(2),
                            ),
                        ),
                    ),
                ),
            ),
        ),
    )


def panel(study, *, close=True, perfect=False):
    analysis = tools["setup"](study, identification=True, repeat=True)
    assigned = analysis.trial.release()
    rows = []
    catalog = {}
    pins = {}
    for i, rater in enumerate(assigned.protocol.raters):
        for answer in assigned.answers_for(rater):
            source = answer.example.source_sha256
            index = int(source, 16)
            event_list = events(index)
            catalog[event_list.window] = event_list
            pins[source] = CueWindow.pin(source, event_list, tick=4)
            label = answer.example.stratum.identity
            if not perfect and index == 1:
                label = "two"
            if not perfect and i and index == 2:
                label = None
            rows.append(Identification(rater, answer.token, label))
    rows = tuple(rows)
    export = analysis.preview(identifications=rows)
    if close:
        analysis.close(approved_export=export, identifications=rows)
    plan = CuePlan(export, "lift", "drift", "cm", tuple(pins.values()))
    return analysis, rows, plan, catalog


def test_one_isolated_cue_leads_to_the_permitted_sample(study):
    analysis, rows, plan, catalog = panel(study)
    result = compare_cue(
        analysis,
        rows,
        plan,
        revision=lambda: 0,
        grant=lambda: plan.fingerprint,
        load=catalog.__getitem__,
    )
    assert (result.sources, result.raters) == (6, 2)
    assert (result.detected.count, result.detected.sources, result.detected.mean) == (9, 5, 1)
    assert (result.missed.count, result.missed.sources, result.missed.mean) == (2, 1, 9)
    assert result.abstained.count == 1 and result.difference == -8
    assert result.limitation and "exploratory" in result.limitation.lower()
    assert {c.rater for c in result.missed.cases} == {1, 2}
    for case in result.missed.cases:
        assert case.window == events(1).window
        assert (case.tick, case.seconds, case.sample) == (4, Fraction(2, 15), 8)
    assert all(row.token not in str(result) and row.rater not in str(result) for row in rows)


def test_empty_cell_withholds_contrast(study):
    analysis, rows, plan, catalog = panel(study, perfect=True)
    result = compare_cue(
        analysis,
        rows,
        plan,
        revision=lambda: 0,
        grant=lambda: plan.fingerprint,
        load=catalog.__getitem__,
    )
    assert result.missed.mean is None and result.difference is None
    assert "empty" in result.limitation.lower()


@pytest.mark.parametrize(
    "mode",
    [
        "open",
        "incomplete",
        "denied",
        "altered",
        "later_edit",
        "wrong_tick",
        "duplicate",
        "changed",
        "revoked",
        "unavailable",
        "control",
    ],
)
def test_never_reveal_unapproved_or_unverified_diagnostics(study, mode):
    analysis, rows, plan, catalog = panel(study, close=mode != "open")
    if mode == "incomplete":
        rows = rows[1:]
    if mode == "wrong_tick":
        plan = replace(plan, windows=tuple(replace(pin, tick=5) for pin in plan.windows))
    if mode == "duplicate":
        plan = replace(plan, windows=plan.windows[1:] + plan.windows[-1:])
    approval = None if mode == "denied" else plan.fingerprint
    if mode == "changed":
        plan = replace(plan, unit="mm")
    reads = []

    def load(window):
        nonlocal approval
        reads.append(window)
        if mode == "revoked" and len(reads) == 6:
            approval = None
        if mode == "control":
            study[1][0] = None
        if mode == "unavailable":
            raise RuntimeError("private location")
        if mode == "later_edit" and len(reads) == 6:
            catalog[reads[0]] = catalog[window]
        if mode == "altered":
            return (
                events(10).model_copy(update={"window": events(1).window})
                if window == events(1).window
                else catalog[window]
            )
        return catalog[window]

    with pytest.raises(ValueError, match="cue_unavailable") as error:
        compare_cue(analysis, rows, plan, revision=lambda: 0, grant=lambda: approval, load=load)
    assert str(error.value) == "cue_unavailable"
    if mode in ("open", "incomplete", "denied", "changed", "duplicate"):
        assert not reads


@pytest.mark.parametrize("mode", ["withdraw", "source", "regrant"])
def test_a_late_change_outside_the_current_callback_withholds_all_cases(study, mode):
    analysis, rows, plan, catalog = panel(study)
    version = 0
    reads = []

    def load(window):
        nonlocal version
        reads.append(window)
        if mode == "source" and len(reads) == 2 * len(plan.windows):
            catalog[reads[0]] = catalog[window]
            version += 1
        return catalog[window]

    after_load = 0

    def grant():
        nonlocal version, after_load
        if len(reads) == 2 * len(plan.windows):
            after_load += 1
        if mode != "source" and after_load == 2:
            original = study[1][0]
            study[1][0] = None
            version += 1
            if mode == "regrant":
                study[1][0] = original
                version += 1
        return plan.fingerprint

    with pytest.raises(ValueError, match="cue_unavailable"):
        compare_cue(analysis, rows, plan, grant=grant, load=load, revision=lambda: version)


@pytest.mark.parametrize(
    "start,end", [(None, None), (-1, -1), (False, 0), (0, False), (1, 1.0), (0, None)]
)
def test_unknown_revision_never_releases_cases(study, start, end):
    analysis, rows, plan, catalog = panel(study)
    version = start

    def load(window):
        nonlocal version
        version = end
        return catalog[window]

    with pytest.raises(ValueError, match="cue_unavailable"):
        compare_cue(
            analysis,
            rows,
            plan,
            grant=lambda: plan.fingerprint,
            load=load,
            revision=lambda: version,
        )
