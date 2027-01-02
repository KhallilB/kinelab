import json
import select
import subprocess
import sys
from contextlib import contextmanager

import pytest

from kinelab.publication import PublicationError, open_receipt, publish_receipt
from kinelab.receipt import resolve_receipt
from kinelab.snapshot import SnapshotError, capture

_CHILD = """
import sys
from pathlib import Path
from kinelab import publication

operation, folder, run_id = sys.argv[1:]
root = Path(folder)
store = root / "results"
if operation == "read":
    try:
        print(publication.open_receipt(store, run_id, approved_project="locomotion").seed)
    except publication.PublicationError as exc:
        print(str(exc))
    sys.exit(0)

link = publication.os.link
def paused_link(*args, **kwargs):
    print("staged", flush=True)
    if sys.stdin.readline() != "finalize\\n":
        raise RuntimeError("missing test signal")
    link(*args, **kwargs)

publication.os.link = paused_link
try:
    publication.publish_receipt(
        sys.stdin.readline(), root, store, approved_project="locomotion"
    )
except publication.PublicationError as exc:
    print(str(exc))
else:
    print("published")
"""


@pytest.fixture
def evidence(tmp_path):
    def artifact(name, contents):
        (tmp_path / name).write_text(contents, encoding="utf-8")
        return {"id": name, **capture(tmp_path, name).model_dump()}

    dataset = artifact("dataset", "synthetic motion")
    evaluator = artifact("evaluator", "synthetic evaluator")
    coverage = (
        'schema = "coverage-v1"\n'
        'split = "test"\n'
        f'dataset_sha256 = "{dataset["sha256"]}"\n'
        f'evaluator_sha256 = "{evaluator["sha256"]}"\n'
        'windows = ["walk"]\n'
    )
    return {
        "schema": "run-receipt-v1",
        "run_id": "synthetic-01",
        "project": "locomotion",
        "dataset": dataset,
        "evaluator": evaluator,
        "code": artifact("code", "synthetic launcher"),
        "policy": artifact("policy", "synthetic contact policy"),
        "environment_lock": artifact("environment", "synthetic dependency lock"),
        "seed": 42,
        "invocation": {"entrypoint": "score", "arguments": []},
        "inputs": [artifact("config", "synthetic configuration")],
        "outputs": [artifact("scores", "synthetic measurement")],
        "plan": artifact("plan", coverage),
        "inventory": artifact("inventory", coverage),
        "model": {"kind": "absent"},
    }


@contextmanager
def _writer(root, evidence):
    with subprocess.Popen(
        [sys.executable, "-c", _CHILD, "write", str(root), evidence["run_id"]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write(json.dumps(evidence) + "\n")
            process.stdin.flush()
            ready, _, _ = select.select([process.stdout], [], [], 10)
            assert ready and process.stdout.readline() == "staged\n"
            yield process
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)


def _read(root, run_id):
    result = subprocess.run(
        [sys.executable, "-c", _CHILD, "read", str(root), run_id],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return result.stdout.strip()


def test_interrupted_writer_leaves_no_visible_receipt_and_can_retry(tmp_path, evidence):
    store = tmp_path / "results"
    store.mkdir()
    with _writer(tmp_path, evidence) as writer:
        writer.kill()
        assert writer.wait(timeout=10) < 0

    assert _read(tmp_path, evidence["run_id"]) == "run_unavailable"
    path = publish_receipt(json.dumps(evidence), tmp_path, store, approved_project="locomotion")
    assert path.is_file()
    assert _read(tmp_path, evidence["run_id"]) == "42"


def test_competing_processes_keep_one_intact_receipt_across_retries(tmp_path, evidence):
    store = tmp_path / "results"
    store.mkdir()
    candidate = evidence | {"seed": 57}
    with _writer(tmp_path, evidence) as first, _writer(tmp_path, candidate) as second:
        for writer in (first, second):
            writer.stdin.write("finalize\n")
            writer.stdin.flush()
        outcomes = [writer.communicate(timeout=10)[0].strip() for writer in (first, second)]
        assert [first.returncode, second.returncode] == [0, 0]

    assert sorted(outcomes) == ["published", "run_exists"]
    winner, loser = (
        (evidence, candidate) if outcomes[0] == "published" else (candidate, evidence)
    )
    with pytest.raises(PublicationError, match="^run_exists$"):
        publish_receipt(json.dumps(loser), tmp_path, store, approved_project="locomotion")
    assert _read(tmp_path, evidence["run_id"]) == str(winner["seed"])
    receipt = open_receipt(store, evidence["run_id"], approved_project="locomotion")
    assert json.loads(receipt.model_dump_json()) == winner
    resolve_receipt(receipt, tmp_path, approved_project="locomotion")


def test_unverified_snapshot_never_commits_receipt(tmp_path, evidence):
    store = tmp_path / "results"
    store.mkdir()
    (tmp_path / evidence["inputs"][0]["path"]).write_bytes(b"changed")
    with pytest.raises(SnapshotError, match="^stale_input$"):
        publish_receipt(json.dumps(evidence), tmp_path, store, approved_project="locomotion")
    with pytest.raises(PublicationError, match="^run_unavailable$"):
        open_receipt(store, evidence["run_id"], approved_project="locomotion")


def test_reader_will_not_confuse_run_identities(tmp_path, evidence):
    store = tmp_path / "results"
    store.mkdir()
    path = publish_receipt(json.dumps(evidence), tmp_path, store, approved_project="locomotion")
    path.write_text(json.dumps(evidence | {"run_id": "unrelated"}), encoding="utf-8")
    with pytest.raises(PublicationError, match="^run_mismatch$"):
        open_receipt(store, evidence["run_id"], approved_project="locomotion")
    with pytest.raises(PublicationError, match="^invalid_run_id$"):
        open_receipt(store, "../unrelated", approved_project="locomotion")


def test_projects_can_share_store_and_run_id_without_sharing_receipts(tmp_path, evidence):
    store = tmp_path / "results"
    store.mkdir()
    run_id = evidence["run_id"]
    original = publish_receipt(
        json.dumps(evidence), tmp_path, store, approved_project="locomotion"
    )
    with pytest.raises(PublicationError, match="^run_unavailable$"):
        open_receipt(store, run_id, approved_project="turning")
    with pytest.raises(PublicationError, match="^invalid_project$"):
        open_receipt(store, run_id, approved_project="../locomotion")

    other = evidence | {"project": "turning", "seed": 5}
    second = publish_receipt(json.dumps(other), tmp_path, store, approved_project="turning")
    assert open_receipt(store, run_id, approved_project="locomotion").seed == 42
    assert open_receipt(store, run_id, approved_project="turning").seed == 5
    second.write_bytes(original.read_bytes())
    with pytest.raises(PublicationError, match="^project_mismatch$"):
        open_receipt(store, run_id, approved_project="turning")
