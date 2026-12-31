"""Print the plan for a synthetic experiment using temporary sample inputs."""

import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from kinelab.admission import Policy, Source
from kinelab.preview import ExperimentPreview
from kinelab.projects import Selection, resolve_project
from kinelab.snapshot import capture

MOTION_SHA256 = "e4094b4cdfabb8786d8c9a555d9ca85bbecd8e003f4b27b5868496d56bf2cd4c"


def main() -> None:
    with TemporaryDirectory(prefix="kinelab-preview-") as directory:
        registry = Path(directory) / "projects.toml"
        registry.write_text(
            """schema = "projects-v1"
[projects.synthetic]
root = "."
policy_version = "demo-v1"
capabilities = ["coverage"]
""",
            encoding="utf-8",
        )
        registry.with_name("synthetic-motion").write_bytes(b"synthetic motion\n")
        participants = frozenset({"synthetic-participant"})
        source = Source(
            id="synthetic-motion",
            sha256=MOTION_SHA256,
            purposes=frozenset({"synthetic-measurement"}),
            participants=participants,
            split="test",
            parents=(),
        )
        policy = Policy("demo-v1", participants, (source,))

        def select() -> Selection:
            return resolve_project(registry, {"project": "synthetic", "capability": "coverage"})

        service = ExperimentPreview(
            select,
            lambda selection: policy,
            lambda selection, name: capture(selection.root, name).sha256,
        )
        print(json.dumps(asdict(service.preview()), sort_keys=True))


if __name__ == "__main__":
    main()
