"""Run the fixed synthetic measurement on a trusted local POSIX host."""

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory, mkdtemp

from .preview import ExperimentPreview, Plan, ValidatedExperiment, _require_approval
from .publication import PublicationError, publish_receipt
from .receipt import Artifact, Invocation, InvocationArgument, ModelAbsent, _RunReceipt
from .snapshot import SnapshotError, capture

_COMMAND = ("/usr/bin/wc", "-c")


class ExecutionError(RuntimeError):
    """The sample could not start or produce verified output."""


class WriterBusy(ExecutionError):
    """The project lock was unavailable before any producer could start."""


def _plan_bytes(plan: Plan) -> bytes:
    return json.dumps(asdict(plan), sort_keys=True).encode()


def _input_digest(current: ValidatedExperiment) -> str:
    (expected,) = current.plan.expected_inputs
    return next(item.sha256 for item in current.inventory.sources if item.id == expected)


def _check_paths(root: Path, fd: int | None = None) -> None:
    if root.resolve(strict=True) != root or (fd is not None and not os.path.samefile(root, fd)):
        raise ExecutionError("stale_root")
    metadata = (root / "synthetic-motion").lstat()
    if not S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise ExecutionError("invalid_input")


@contextmanager
def _writer(root: Path) -> Iterator[int]:
    if os.name != "posix":
        raise ExecutionError("execution_failed")
    import fcntl

    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WriterBusy("writer_busy") from None
        yield fd
    finally:
        os.close(fd)


def _measure(data: bytes) -> bytes:
    with TemporaryDirectory() as folder:
        result = subprocess.run(
            _COMMAND,
            cwd=folder,
            env={},
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
        )
    count = result.stdout.strip()
    if count != str(len(data)).encode("ascii"):
        raise ExecutionError("invalid_result")
    return count + b"\n"


def _coverage(dataset_hash: str, evaluator: Artifact, window: str) -> bytes:
    return (
        'schema = "coverage-v1"\n'
        'split = "test"\n'
        f'dataset_sha256 = "{dataset_hash}"\n'
        f'evaluator_sha256 = "{evaluator.sha256}"\n'
        f'windows = ["{window}"]\n'
    ).encode("ascii")


def _attach(
    current: ValidatedExperiment,
    store: Path,
    data: bytes,
    output: bytes,
    reserved_run_id: str | None,
) -> str:
    root = current.selection.root
    with ExitStack() as rollback:
        if reserved_run_id is None:
            folder = Path(mkdtemp(prefix="run-", dir=root))
        else:
            folder = root / reserved_run_id
            folder.mkdir(mode=0o700)
        rollback.callback(shutil.rmtree, folder)
        receipt = _receipt(folder, current, data, output)
        try:
            publish_receipt(
                receipt.model_dump_json(), root, store, approved_project=receipt.project
            )
        except PublicationError as error:
            if str(error) == "publication_unconfirmed":
                rollback.pop_all()  # The receipt may already be visible.
            raise
        rollback.pop_all()
        return receipt.run_id


def _receipt(
    folder: Path, current: ValidatedExperiment, data: bytes, output: bytes
) -> _RunReceipt:
    plan = current.plan
    (expected,) = plan.expected_inputs

    def save(name: str, content: bytes) -> Artifact:
        path = folder / name
        path.write_bytes(content)
        return Artifact(
            id=name,
            path=path.relative_to(current.selection.root).as_posix(),
            size=len(content),
            sha256=sha256(content).hexdigest(),
        )

    dataset = save("synthetic-motion", data)
    evaluator = save("evaluator", json.dumps(_COMMAND).encode())
    binary = sha256(Path(_COMMAND[0]).read_bytes()).hexdigest()
    return _RunReceipt(
        schema="run-receipt-v1",
        run_id=folder.name,
        project=current.selection.project,
        dataset=dataset,
        evaluator=evaluator,
        code=save("code", Path(__file__).read_bytes()),
        policy=save("policy", _plan_bytes(plan)),
        environment_lock=save("environment", f"wc sha256 {binary}\n".encode()),
        seed=0,
        invocation=Invocation(
            entrypoint=plan.action,
            arguments=(InvocationArgument(option="stdin", artifact_id=dataset.id),),
        ),
        inputs=(),
        outputs=(save("bytes", output),),
        plan=save("plan", _coverage(_input_digest(current), evaluator, expected)),
        inventory=save("inventory", _coverage(dataset.sha256, evaluator, dataset.id)),
        model=ModelAbsent(kind="absent"),
    )


def execute_sample(
    service: ExperimentPreview,
    plan: Plan,
    *,
    is_approved: Callable[[str], bool],
    store: Path,
    cpu_slot: AbstractContextManager[None] | None = None,
    reserved_run_id: str | None = None,
) -> str:
    """Enter the host's CPU slot before validating approval and taking the project lock."""
    with cpu_slot if cpu_slot is not None else nullcontext():
        try:
            _require_approval(plan.fingerprint, is_approved)
            root = service._selection().root
            _check_paths(root)
            current = service.validate_execution(plan, is_approved)
            if current.selection.root != root:
                raise ExecutionError("stale_root")
            with _writer(root) as fd:
                _check_paths(root, fd)
                for name in current.inventory.required:
                    capture(root, name)
                (data,) = current.admission.use(
                    current.inventory, lambda name: (root / name).read_bytes()
                )
                service.validate_execution(plan, is_approved)
                _check_paths(root, fd)
                if reserved_run_id is not None:
                    if type(reserved_run_id) is not str or not re.fullmatch(
                        r"run-[0-9a-f]{64}", reserved_run_id
                    ):
                        raise ExecutionError("invalid_run_id")
                    if os.path.lexists(root / reserved_run_id):
                        raise ExecutionError("run_exists")
                output = _measure(data)
                _check_paths(root, fd)
                service.validate_execution(plan, is_approved)
                _check_paths(root, fd)
                return _attach(current, store, data, output, reserved_run_id)
        except SnapshotError:
            raise ExecutionError("invalid_input") from None
        except (OSError, subprocess.SubprocessError):
            raise ExecutionError("execution_failed") from None
