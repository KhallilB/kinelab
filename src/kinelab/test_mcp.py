import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from shutil import copytree

import pytest

try:
    import mcp
except ModuleNotFoundError as error:
    if error.name != "mcp":
        raise
    pytestmark = pytest.mark.skip(reason="Requires the mcp extra")
else:
    from anyio import run_process

    pytestmark = pytest.mark.anyio

DEMO = Path(__file__).parents[2] / "examples" / "verified-run"
TOOL = "comparison_summary"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def catalog(tmp_path):
    return copytree(DEMO, tmp_path / "hidden-root") / "comparisons.toml"


@asynccontextmanager
async def connect(catalog, alias="stop"):
    server = mcp.StdioServerParameters(
        command=sys.executable,
        args=["-m", "kinelab.mcp", "--catalog", str(catalog), "--alias", alias],
    )
    async with mcp.stdio_client(server) as streams, mcp.ClientSession(*streams) as session:
        await session.initialize()
        yield session


@pytest.mark.parametrize("alias", ["stop", "partial", "stale", "denied"])
async def test_summary_matches_cli(catalog, alias):
    registry = catalog.with_name("projects.toml")
    original = registry.read_text()
    denied = alias == "denied"
    if denied:
        alias = "stop"
        registry.write_text(original.replace('["coverage"]', "[]"))
    cli = await run_process(
        [
            str(Path(sys.executable).with_name("kinelab")),
            "summary",
            alias,
            "--catalog",
            str(catalog),
            "--json",
        ],
        check=False,
    )
    async with connect(catalog, alias) as session:
        result = await session.call_tool(TOOL)
        assert not result.is_error
        assert result.structured_content == json.loads(cli.stdout)
        assert json.loads(result.content[0].text) == result.structured_content
        if denied:
            assert result.structured_content["status"] == "denied"
            registry.write_text(original)
            retry = await session.call_tool(TOOL)
            assert retry.structured_content == result.structured_content


async def test_only_host_can_choose_comparison(catalog):
    async with connect(catalog) as session:
        capabilities = session.initialize_result.capabilities
        assert capabilities.resources is capabilities.prompts is None
        with pytest.raises(mcp.MCPError):
            await session.list_resources()
        [tool] = (await session.list_tools()).tools
        assert tool.name == TOOL
        assert "reconnect" in tool.description.lower()
        assert tool.annotations.read_only_hint
        assert tool.input_schema["additionalProperties"] is False
        assert not tool.input_schema["properties"]
        assert tool.output_schema
        for name, arguments in [
            (TOOL, {"project": "hidden"}),
            (TOOL, {"alias": "../hidden"}),
            (TOOL, {"command": "echo hidden"}),
            ("hidden", {}),
        ]:
            refused = await session.call_tool(name, arguments)
            assert refused.is_error and refused.structured_content is None
            assert "hidden" not in refused.model_dump_json()
        assert (await session.call_tool(TOOL)).structured_content["status"] == "matched"


async def test_open_session_rechecks_access_and_evidence(catalog):
    registry = catalog.with_name("projects.toml")
    async with connect(catalog) as session:

        async def code():
            return (await session.call_tool(TOOL)).structured_content["code"]

        approved = registry.read_text()
        registry.write_text(approved.replace("demo-v1", "demo-v2"))
        assert await code() == "project_changed"
        registry.write_text(approved.replace('["coverage"]', "[]"))
        assert await code() == "project_denied"
        registry.write_text(approved)
        original = catalog.read_text()
        catalog.write_text(original.replace(".stop", ".other").replace(".partial", ".stop"))
        assert await code() == "catalog_changed"
        catalog.write_text(original)
        catalog.with_name("result.csv").write_text("window,drift_mm\nstop,7\n")
        assert await code() == "artifact_changed"
