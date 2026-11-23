"""Both servers over real stdio subprocesses."""

import json

from fastmcp import Client

from agent.ground_truth import expected_top5
from agent.tools.mcp.transport import server_transport
from agent.verify import COMPARE_KEYS, REFERENCE_CODE


async def test_normal_mode_exposes_every_tool():
    async with Client(server_transport("normal")) as c:
        names = {t.name for t in await c.list_tools()}
    assert len(names) == 22
    assert {"list_support_tickets", "get_balance_history", "get_churn_risk"} <= names


async def test_codemode_exposes_only_meta_tools_regardless_of_catalog_size():
    for extra in (0, 40):
        async with Client(server_transport("codemode", extra)) as c:
            names = {t.name for t in await c.list_tools()}
        assert names == {"search", "get_schema", "execute"}


async def test_padding_tools_grow_the_normal_catalog():
    async with Client(server_transport("normal", 25)) as c:
        assert len(await c.list_tools()) == 22 + 25


async def test_codemode_search_finds_tools_on_demand():
    async with Client(server_transport("codemode")) as c:
        res = await c.call_tool("search", {"query": "churn"})
    assert "get_churn_risk" in res.content[0].text


async def test_codemode_reference_script_matches_ground_truth():
    async with Client(server_transport("codemode")) as c:
        res = await c.call_tool("execute", {"code": REFERENCE_CODE})
    got, truth = json.loads(res.content[0].text), expected_top5()
    assert len(got) == len(truth) == 5
    for g, t in zip(got, truth, strict=True):
        assert all(g[k] == t[k] for k in COMPARE_KEYS)
