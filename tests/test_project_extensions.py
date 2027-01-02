import pytest

from kinelab import projects


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "projects.toml"
    entries = ['schema="projects-v1"']
    for project, term in (("basketball", "Play"), ("dance", "Phrase")):
        (tmp_path / project).mkdir()
        entries.append(f"""
[projects.{project}]
root="{project}"
policy_version="v1"
operator="demo"
capabilities=["motion"]
[projects.{project}.extensions]
terminology={{segment="{term}"}}
rig="human-v1"
taxonomy="{project}-v1"
annotations="marks-v1"
providers=["sample-v1"]
metrics=["distance-v1"]
export="table-v1"
""")
    path.write_text("\n".join(entries))
    return path


def request(project):
    return {"project": project, "capability": "motion"}


def test_switch_and_host_approval(registry):
    session = projects.ProjectSession(registry, operator="demo")
    old = None
    for project, term in (("basketball", "Play"), ("dance", "Phrase"), ("basketball", "Play")):
        selected = session.switch(request(project))
        assert selected.extensions.terminology.segment == term
        assert selected.extensions.taxonomy == project + "-v1"
        if old is not None:
            with pytest.raises(PermissionError):
                session.provider(
                    old,
                    "sample-v1",
                    approved=projects.ProviderGrant(old, frozenset({"sample-v1"})),
                )
        old = selected
        assert (
            session.provider(
                selected,
                "sample-v1",
                approved=projects.ProviderGrant(selected, frozenset({"sample-v1"})),
            )
            == selected.root
        )
        with pytest.raises(PermissionError):
            session.provider(selected, "sample-v1", approved=None)
        with pytest.raises(PermissionError):
            session.provider(
                selected,
                "other-v1",
                approved=projects.ProviderGrant(selected, frozenset({"other-v1"})),
            )


@pytest.mark.parametrize("change", ["demo", "marks-v1", "motion", "bad", "switch"])
def test_invalidated_session_stays_closed(registry, change):
    session = projects.ProjectSession(registry, operator="demo")
    selected = session.switch(request("dance"))
    original = registry.read_text()

    def read():
        return session.provider(
            selected,
            "sample-v1",
            approved=projects.ProviderGrant(selected, frozenset({"sample-v1"})),
        )

    if change == "switch":
        with pytest.raises(PermissionError):
            session.switch(request("missing"))
    else:
        registry.write_text(original.replace(change, "other") if change != "bad" else "?")
        with pytest.raises((ValueError, PermissionError)):
            read()
    registry.write_text(original)
    with pytest.raises(PermissionError):
        read()
    with pytest.raises(PermissionError):
        projects.ProjectSession(registry, operator="other").switch(request("dance"))


def test_unversioned_declaration_rejected(registry):
    registry.write_text(registry.read_text().replace("marks-v1", "marks"))
    with pytest.raises(ValueError, match="invalid_registry"):
        projects.resolve_project(registry, request("dance"))


def test_motion_identity():
    from kinelab.motion_reference import MotionReference

    data = {
        "skeleton": "human-v1",
        "revision": "take-1",
        "project": "dance",
        "source_id": "clip:1",
        "sequence_id": "turn.1",
        "timebase": {"numerator": 1001, "denominator": 30000},
        "units": "[ft_i]",
        "frame": 0,
        "space": "world",
    }
    ref = MotionReference(**data)
    assert MotionReference.model_validate_json(ref.model_dump_json()).model_dump() == data
    for key in ("revision", "project", "source_id", "sequence_id"):
        assert ref != MotionReference(**(data | {key: "other"}))
    for key, value in {
        "skeleton": "human",
        "timebase": {"numerator": 0, "denominator": 1},
        "frame": True,
        "space": "",
        "units": "",
        "revision": "",
    }.items():
        with pytest.raises(ValueError):
            MotionReference(**(data | {key: value}))


def test_reopening_same_project_requires_fresh_grant(registry):
    session = projects.ProjectSession(registry, operator="demo")
    first = session.switch(request("dance"))
    second = session.switch(request("dance"))
    with pytest.raises(PermissionError):
        session.provider(
            second,
            "sample-v1",
            approved=projects.ProviderGrant(first, frozenset({"sample-v1"})),
        )


def test_revoked_grant_clears_selection(registry):
    session = projects.ProjectSession(registry, operator="demo")
    selected = session.switch(request("dance"))
    grant = projects.ProviderGrant(selected, frozenset({"sample-v1"}))
    for approval in (None, grant):
        with pytest.raises(PermissionError):
            session.provider(selected, "sample-v1", approved=approval)


@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "missing",
        "duplicate",
        "untrusted",
        "stale",
        "revoked",
        "denied",
        "wrong",
        "discovery",
        "execution",
    ],
)
def test_plugin(registry, monkeypatch, case):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from kinelab import extensions as ext

    session = projects.ProjectSession(registry, operator="demo")
    selected = session.switch(request("dance"))
    grant = projects.ProviderGrant(selected, frozenset({"sample-v1"}))
    pin = ext.TrustedPlugin("demo-plugin", "1.0", "demo:run")

    def execute(project):
        if case == "execution":
            session.switch(request("basketball"))
        return project.project

    load = Mock(return_value=execute)
    point = SimpleNamespace(
        dist=SimpleNamespace(name=pin.distribution, version="2" if case == "stale" else "1.0"),
        value=pin.target,
        load=load,
    )

    def discover(*, group, name):
        if case == "discovery":
            session.switch(request("basketball"))
        assert group == "kinelab.projects.v1" and name == "motion.sample-v1"
        return [point] * {"missing": 0, "duplicate": 2}.get(case, 1)

    monkeypatch.setattr(ext, "entry_points", discover)
    if case == "revoked":
        registry.write_text(registry.read_text().replace("marks-v1", "marks-v2"))

    trusted = pin
    if case == "untrusted":
        trusted = None
    elif case == "wrong":
        trusted = ext.TrustedPlugin("other", "1.0", "demo:run")

    def run():
        return ext.run_provider(
            session,
            selected,
            "sample-v1",
            approved=None if case == "denied" else grant,
            trusted=trusted,
        )

    if case == "ok":
        assert run() == "dance"
    else:
        with pytest.raises(PermissionError):
            run()
        if case == "execution":
            load.assert_called_once()
        else:
            load.assert_not_called()
