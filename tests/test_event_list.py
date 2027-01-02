from fractions import Fraction
from sqlite3 import OperationalError

import pytest

from kinelab.event_list import (
    Diagnostic,
    DisplayedSample,
    EventList,
    EventListError,
    ObservedAction,
    WindowRef,
    render_event_list,
)
from kinelab.observed_motion import Action, Timebase

WINDOW = WindowRef(
    project="movement", recording_id="synthetic-handoff", revision="r1", interval_id="handoff"
)


def sample_event_list():
    return EventList(
        window=WINDOW,
        source_timebase=Timebase(numerator=1, denominator=30),
        samples=(
            DisplayedSample(displayed_sample=9, seconds=Fraction(3, 20), source_tick=None),
            DisplayedSample(
                displayed_sample=8,
                seconds=Fraction(2, 15),
                source_tick=4,
                actions=(
                    ObservedAction(
                        event_id="contact",
                        action=Action(kind="grip", actor_id="receiver"),
                        measurements=(
                            Diagnostic(
                                metric_id="grip-force",
                                unit="N",
                                value=Fraction(13, 2),
                                maximum=Fraction(5),
                            ),
                        ),
                    ),
                    ObservedAction(
                        event_id="contact",
                        action=Action(kind="release", actor_id="giver"),
                        measurements=(
                            Diagnostic(
                                metric_id="release-travel",
                                unit="cm",
                                value=Fraction(1, 2),
                                maximum=Fraction(2),
                            ),
                        ),
                    ),
                ),
            ),
        ),
    )


def fixture_text():
    return render_event_list(
        WINDOW, can_inspect=lambda _: True, load=lambda _: sample_event_list()
    )


def test_authorized_text_distinguishes_the_same_pin_in_two_projects():
    window = WINDOW.model_copy(update={"project": "robotics"})
    events = sample_event_list().model_copy(update={"window": window})
    other_text = render_event_list(window, can_inspect=lambda _: True, load=lambda _: events)
    assert "Project movement." in fixture_text()
    assert "Project robotics." in other_text


def test_inspector_finds_planted_error_and_steps_to_gap():
    text = fixture_text()
    assert "Window handoff" in text
    exact, gap = text.split("Displayed sample 9")
    assert "Displayed sample 8. Time 2/15 s. Source tick 4." in exact
    assert "Actor receiver. Action grip. Event contact." in exact
    assert "grip-force measured 13/2 N. Maximum 5 N. Above maximum." in exact
    assert "Actor giver. Action release. Event contact." in exact
    assert "release-travel measured 1/2 cm. Maximum 2 cm. Within maximum." in exact
    assert "Time 3/20 s. Source tick unavailable." in gap
    assert "receiver" not in gap and "giver" not in gap and "grip-force" not in gap


@pytest.mark.parametrize("allowed", [False, None])
def test_rater_or_unknown_grant_cannot_load_any_diagnostic(allowed):
    def load(_):
        pytest.fail("diagnostic data was requested without access")

    with pytest.raises(EventListError, match="^diagnostics_denied$"):
        render_event_list(WINDOW, can_inspect=lambda _: allowed, load=load)


def test_recording_revision_must_match_the_authorized_window():
    events = sample_event_list()
    stale = events.model_copy(update={"window": WINDOW.model_copy(update={"revision": "r0"})})
    with pytest.raises(EventListError, match="^window_mismatch$"):
        render_event_list(WINDOW, can_inspect=lambda _: True, load=lambda _: stale)


def test_revocation_during_load_refuses_the_entire_text():
    allowed = True

    def load(_):
        nonlocal allowed
        allowed = False
        return sample_event_list()

    with pytest.raises(EventListError, match="^diagnostics_denied$"):
        render_event_list(WINDOW, can_inspect=lambda _: allowed, load=load)


@pytest.mark.parametrize("false_tick", [4, 5])
def test_displayed_gap_cannot_claim_a_nearby_source_tick(false_tick):
    events = sample_event_list()
    gap, observed = events.samples
    forged_gap = gap.model_copy(update={"source_tick": false_tick})
    events = events.model_copy(update={"samples": (observed, forged_gap)})
    with pytest.raises(EventListError, match="^invalid_event_list$"):
        render_event_list(WINDOW, can_inspect=lambda _: True, load=lambda _: events)


@pytest.mark.parametrize(
    "provider,error",
    [("access", "diagnostics_denied"), ("load", "diagnostics_unavailable")],
)
def test_database_provider_failure_hides_diagnostics(provider, error):
    def failing_provider(_):
        raise OperationalError("synthetic-hidden-condition and storage details")

    access = failing_provider if provider == "access" else lambda _: True
    load = (
        failing_provider if provider == "load" else lambda _: pytest.fail("loaded after denial")
    )
    with pytest.raises(EventListError, match=f"^{error}$"):
        render_event_list(WINDOW, can_inspect=access, load=load)


class _UnexpectedActor:
    def __repr__(self):
        print("synthetic identifying provider value")
        return "unexpected actor"


@pytest.mark.parametrize(
    "actor_id",
    ["receiver\nSynthetic hidden condition", _UnexpectedActor()],
    ids=["control-character", "unexpected-type"],
)
def test_nested_constructed_action_labels_cannot_reach_output(actor_id, capsys):
    events = sample_event_list()
    gap, observed = events.samples
    grip, release = observed.actions
    action = Action.model_construct(kind="grip", actor_id=actor_id)
    forged = grip.model_copy(update={"action": action})
    observed = observed.model_copy(update={"actions": (forged, release)})
    events = events.model_copy(update={"samples": (observed, gap)})
    with pytest.raises(EventListError, match="^invalid_event_list$"):
        render_event_list(WINDOW, can_inspect=lambda _: True, load=lambda _: events)

    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("missing", ["kind", "actor_id", "numerator", "denominator"])
def test_missing_nested_field_refuses_the_entire_view(missing):
    events = sample_event_list()
    gap, observed = events.samples
    grip, release = observed.actions
    if missing in Action.model_fields:
        fields = grip.action.model_dump(exclude={missing})
        forged = grip.model_copy(update={"action": Action.model_construct(**fields)})
        observed = observed.model_copy(update={"actions": (forged, release)})
        events = events.model_copy(update={"samples": (observed, gap)})
    else:
        fields = events.source_timebase.model_dump(exclude={missing})
        events = events.model_copy(
            update={"source_timebase": Timebase.model_construct(**fields)}
        )
    with pytest.raises(EventListError, match="^invalid_event_list$"):
        render_event_list(WINDOW, can_inspect=lambda _: True, load=lambda _: events)


if __name__ == "__main__":
    print(fixture_text())
