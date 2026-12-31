"""Generate the local workspace from approved public samples."""

from pathlib import Path

from kinelab.workspace_view import workspace_view

APPROVED = {
    "movement": "851d98e2263d4ebcb198012ae10a3e2b5e6e916a91933ba5c83129ecaf6dc7ef",
    "layers": "969a14bec3491267903bb955a7938d577f3deef9a7b032e95bfdf97ac565ed12",
    "blank": "f0154bb555730043117ddadc85198f50122cc34d370e5b7ee86fa4f9e05e2daf",
}


def render() -> str:
    samples = Path(__file__).with_name("workspaces")
    return workspace_view(
        ((samples / f"{name}.toml").read_bytes(), digest, "demo-v1")
        for name, digest in APPROVED.items()
    )


if __name__ == "__main__":
    print(render())
