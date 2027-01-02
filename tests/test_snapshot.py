import pytest

from kinelab.snapshot import SnapshotError, capture, verify


def test_one_byte_change_blocks_each_project_independently(tmp_path):
    possession = tmp_path / "possession"
    handoff = tmp_path / "handoff"
    name = "exports/window.bin"
    for root in (possession, handoff):
        (root / name).parent.mkdir(parents=True)
    (possession / name).write_bytes(b"abc")
    (handoff / name).write_bytes(b"123")

    stop = capture(possession, name)
    transfer = capture(handoff, name)
    assert stop.size == 3
    assert stop.sha256 == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"

    (possession / name).write_bytes(b"axc")
    with pytest.raises(SnapshotError, match="stale_input"):
        verify(possession, stop)
    verify(handoff, transfer)
    (handoff / name).write_bytes(b"103")
    with pytest.raises(SnapshotError, match="stale_input"):
        verify(handoff, transfer)


def test_recheck_refuses_missing_and_redirected_file(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "input"
    source.write_bytes(b"abc")
    original = capture(root, "input")
    source.rename(tmp_path / "outside")
    with pytest.raises(SnapshotError, match="unavailable_input"):
        verify(root, original)
    source.symlink_to(tmp_path / "outside")
    with pytest.raises(SnapshotError, match="invalid_path"):
        verify(root, original)


def test_only_canonical_regular_files_below_root_are_eligible(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "input").touch()
    (root / "alias").symlink_to(root, target_is_directory=True)
    (root / "nested").mkdir()
    for path in ("nested", "nested/../input", "./input", "alias/input", str(root / "input")):
        with pytest.raises(SnapshotError):
            capture(root, path)
    (root / "other").hardlink_to(root / "input")
    with pytest.raises(SnapshotError):
        capture(root, "other")


def test_snapshot_requires_exact_folder_and_file_names(tmp_path):
    folder = tmp_path / "Recordings"
    folder.mkdir()
    (folder / "Stop.bin").write_bytes(b"abc")
    capture(tmp_path, "Recordings/Stop.bin")
    for path in ("recordings/Stop.bin", "Recordings/stop.bin"):
        with pytest.raises(SnapshotError):
            capture(tmp_path, path)
