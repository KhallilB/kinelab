"""Check both archive inventories before installing a local build."""

import sys
import tarfile
import tomllib
import zipfile
from collections import Counter
from pathlib import Path

VERSION = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
ROOT = f"kinelab-{VERSION}"
MODULES = {
    "kinelab/comparisons/__init__.py",
    "kinelab/comparisons/context.py",
    "kinelab/comparisons/coverage.py",
    "kinelab/comparisons/reopen.py",
    "kinelab/films/__init__.py",
    "kinelab/films/host.py",
    "kinelab/films/review.py",
    "kinelab/studies/__init__.py",
    "kinelab/studies/actions.py",
    "kinelab/studies/supply.py",
    "kinelab/__init__.py",
    "kinelab/ablation.py",
    "kinelab/action_tools.py",
    "kinelab/admission.py",
    "kinelab/analysis.py",
    "kinelab/answer.py",
    "kinelab/assignments.py",
    "kinelab/authority.py",
    "kinelab/balance.py",
    "kinelab/batch.py",
    "kinelab/character_review.py",
    "kinelab/character_studio.py",
    "kinelab/character_variations.py",
    "kinelab/citations.py",
    "kinelab/cli.py",
    "kinelab/compare_preview.py",
    "kinelab/controls.py",
    "kinelab/csv_input.py",
    "kinelab/decision_record.py",
    "kinelab/decision_view.py",
    "kinelab/diagnostics.py",
    "kinelab/events.py",
    "kinelab/event_list.py",
    "kinelab/execution.py",
    "kinelab/feedback.py",
    "kinelab/film_cli.py",
    "kinelab/film_review.py",
    "kinelab/film_session.py",
    "kinelab/film_studio.py",
    "kinelab/film_view.py",
    "kinelab/forensics.py",
    "kinelab/ingest.py",
    "kinelab/hypothesis.py",
    "kinelab/layer_coverage.py",
    "kinelab/mapping.py",
    "kinelab/mcp.py",
    "kinelab/observations.py",
    "kinelab/motion_project.py",
    "kinelab/motion_reference.py",
    "kinelab/movement_library.py",
    "kinelab/media.py",
    "kinelab/pose_tracking.py",
    "kinelab/reconstruction.py",
    "kinelab/observed_motion.py",
    "kinelab/capability.py",
    "kinelab/compatibility.py",
    "kinelab/figures.py",
    "kinelab/character_cohort.py",
    "kinelab/character_library.py",
    "kinelab/character_decisions.py",
    "kinelab/context.py",
    "kinelab/onboarding.py",
    "kinelab/inspection_pack.py",
    "kinelab/isolation.py",
    "kinelab/job_status.py",
    "kinelab/pairing.py",
    "kinelab/paired_tracks.py",
    "kinelab/parquet.py",
    "kinelab/model_answer.py",
    "kinelab/model_review.py",
    "kinelab/metric_parity.py",
    "kinelab/mining.py",
    "kinelab/pool.py",
    "kinelab/privacy.py",
    "kinelab/preview.py",
    "kinelab/profile_motion.py",
    "kinelab/profile_proposals.py",
    "kinelab/projects.py",
    "kinelab/extensions.py",
    "kinelab/consumer.py",
    "kinelab/publication.py",
    "kinelab/quality.py",
    "kinelab/receipt.py",
    "kinelab/review_queue.py",
    "kinelab/regression.py",
    "kinelab/result_bundle.py",
    "kinelab/review_form.py",
    "kinelab/reopen.py",
    "kinelab/repeat.py",
    "kinelab/review_brief.py",
    "kinelab/research_actions.py",
    "kinelab/review_mcp.py",
    "kinelab/recovery.py",
    "kinelab/review_support.py",
    "kinelab/replay_view.py",
    "kinelab/review_return.py",
    "kinelab/review_page.py",
    "kinelab/supply_report.py",
    "kinelab/summary.py",
    "kinelab/tracking.py",
    "kinelab/training_run.py",
    "kinelab/motion_training.py",
    "kinelab/workspace.py",
    "kinelab/workspace_context.py",
    "kinelab/recovery_drill.py",
    "kinelab/ratings.py",
    "kinelab/recording.py",
    "kinelab/snapshot.py",
}


def check(files: list[str], expected: set[str]) -> None:
    observed = Counter(files)
    invalid = [name for name, count in observed.items() if count != 1 or name not in expected]
    missing = expected - observed.keys()
    if invalid or missing:
        raise SystemExit(
            f"Unexpected or duplicate files {invalid!r}, missing {sorted(missing)!r}"
        )


dist = Path(sys.argv[1])
with tarfile.open(dist / f"{ROOT}.tar.gz") as archive:
    source = {"LICENSE", "README.md", "pyproject.toml", "PKG-INFO"}
    source.update(f"src/{module}" for module in MODULES)
    files = []
    for item in archive:
        if item.isdir():
            continue
        if not item.isfile():
            raise SystemExit(f"Unexpected archive member {item.name!r}")
        files.append(item.name)
    check(files, {f"{ROOT}/{path}" for path in source})

with zipfile.ZipFile(dist / f"{ROOT}-py3-none-any.whl") as wheel:
    metadata = {"METADATA", "WHEEL", "RECORD", "entry_points.txt", "licenses/LICENSE"}
    expected = MODULES | {f"{ROOT}.dist-info/{name}" for name in metadata}
    check([item.filename for item in wheel.infolist() if not item.is_dir()], expected)
