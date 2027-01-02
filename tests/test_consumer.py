import hashlib

import pytest


@pytest.fixture
def manifest():
    return {
        "version": "artifact-v1",
        "export": "poses-v1",
        "frames": 2,
        "first": {
            "project": "dance",
            "source_id": "take",
            "sequence_id": "turn",
            "skeleton": "human-v1",
            "revision": "r1",
            "timebase": {"numerator": 1, "denominator": 30},
            "units": "m",
            "frame": 3,
            "space": "world",
        },
        "storage": "assets",
        "path": "poses.bin",
        "sha256": hashlib.sha256(b"poses").hexdigest(),
    }


@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "corrupt",
        "link",
        "missing",
        "denied",
        "revision",
        "units",
        "skeleton",
        "timebase",
        "export",
        "frames",
        "storage",
    ],
)
def test_read(tmp_path, manifest, case):
    from kinelab.consumer import Artifact, read_artifact

    expected = Artifact(**manifest)
    asset = tmp_path / "poses.bin"
    if case == "link":
        (tmp_path / "other").write_bytes(b"poses")
        asset.symlink_to(tmp_path / "other")
    elif case != "missing":
        asset.write_bytes(b"broken" if case == "corrupt" else b"poses")
    if case in ("revision", "units", "skeleton", "timebase"):
        manifest["first"][case] = {
            "revision": "r2",
            "units": "cm",
            "skeleton": "human-v2",
            "timebase": {"numerator": 1, "denominator": 60},
        }[case]
    if case == "frames":
        manifest["frames"] = 3
    if case == "export":
        manifest["export"] = "poses-v2"

    def read():
        return read_artifact(
            manifest,
            roots={} if case == "storage" else {"assets": tmp_path},
            first=expected.first,
            frames=2,
            export="poses-v1",
            approved=lambda digest: (
                1 if case == "denied" else digest == Artifact(**manifest).fingerprint()
            ),
        )

    if case == "ok":
        assert read() == b"poses"
    else:
        with pytest.raises((ValueError, PermissionError)):
            read()


@pytest.mark.parametrize("path", ["/tmp/x", "../x", "a//x", "a/./x", "C:/x", r"a\x", ""])
def test_invalid_path(manifest, path):
    from kinelab.consumer import Artifact

    with pytest.raises(ValueError):
        Artifact(**(manifest | {"path": path}))


@pytest.mark.parametrize(
    "override",
    [{"version": "artifact-v2"}, {"frames": 0}, {"approved": True}, {"sha256": "bad"}],
)
def test_invalid_manifest(manifest, override):
    from kinelab.consumer import Artifact

    with pytest.raises(ValueError):
        Artifact(**(manifest | override))


def test_changed_manifest_loses_approval(manifest, tmp_path):
    from kinelab.consumer import Artifact, read_artifact

    original = Artifact(**manifest)
    (tmp_path / "copy").write_bytes(b"poses")
    with pytest.raises(PermissionError):
        read_artifact(
            manifest | {"path": "copy"},
            roots={"assets": tmp_path},
            first=original.first,
            frames=2,
            export=original.export,
            approved=lambda digest: digest == original.fingerprint(),
        )


def test_unvalidated_model_cannot_bypass_storage_path(manifest, tmp_path):
    from kinelab.consumer import Artifact, read_artifact

    original = Artifact(**manifest)
    (tmp_path / "nested").mkdir()
    (tmp_path / "poses.bin").write_bytes(b"poses")
    with pytest.raises(ValueError):
        read_artifact(
            original.model_copy(update={"path": "../poses.bin"}),
            roots={"assets": tmp_path / "nested"},
            first=original.first,
            frames=2,
            export=original.export,
            approved=lambda _: True,
        )


def test_storage_lookup_revokes_approval(manifest, tmp_path):
    from kinelab.consumer import Artifact, read_artifact

    artifact = Artifact(**manifest)
    approvals = {artifact.fingerprint()}

    class Roots(dict):
        def __getitem__(self, key):
            approvals.clear()
            return super().__getitem__(key)

    (tmp_path / "poses.bin").write_bytes(b"poses")
    with pytest.raises(PermissionError):
        read_artifact(
            manifest,
            roots=Roots(assets=tmp_path),
            first=artifact.first,
            frames=2,
            export=artifact.export,
            approved=approvals.__contains__,
        )


@pytest.mark.parametrize("case", ["negative", "frame", "numerator", "denominator"])
@pytest.mark.parametrize("boundary", ["manifest", "expected"])
def test_unvalidated_motion(manifest, tmp_path, case, boundary):
    from kinelab.consumer import Artifact, read_artifact

    manifest["first"]["frame"] = 1
    first = Artifact(**manifest).first
    if case in ("negative", "frame"):
        bad = first.model_copy(update={"frame": -1 if case == "negative" else True})
    else:
        bad = first.model_copy(
            update={
                "timebase": first.timebase.model_copy(
                    update={case: True if case == "numerator" else 30.0}
                )
            }
        )
    if boundary == "manifest":
        with pytest.raises(ValueError):
            Artifact(**(manifest | {"first": bad}))
        return
    (tmp_path / "poses.bin").write_bytes(b"poses")
    with pytest.raises(ValueError):
        read_artifact(
            manifest,
            roots={"assets": tmp_path},
            first=bad,
            frames=2,
            export="poses-v1",
            approved=lambda _: True,
        )


@pytest.mark.parametrize("count", [True, 1.0])
def test_expected_count_is_strict(manifest, tmp_path, count):
    from kinelab.consumer import Artifact, read_artifact

    manifest["frames"] = 1
    (tmp_path / "poses.bin").write_bytes(b"poses")
    with pytest.raises(ValueError):
        read_artifact(
            manifest,
            roots={"assets": tmp_path},
            first=Artifact(**manifest).first,
            frames=count,
            export="poses-v1",
            approved=lambda _: True,
        )
