"""Tests for telling callers which hosts a test can be scheduled from."""

import json

import pytest
from fastmcp import Client

from perfsonar_mcp import fastmcp_server
from perfsonar_mcp.pscheduler import PSchedulerClient

SCHEDULE_TOOLS = ["schedule_throughput_test", "schedule_latency_test", "schedule_rtt_test"]
LOOKUP_TOOLS = ["lookup_testpoints", "find_pscheduler_services"]


@pytest.fixture
def server_env(monkeypatch) -> None:
    monkeypatch.setenv("PERFSONAR_HOST", "archive.example")
    monkeypatch.setenv("PSCHEDULER_URL", "https://Base.example/pscheduler")
    monkeypatch.setenv("PSCHEDULER_ALLOWED_HOSTS", "two.example, One.example")


def test_client_lists_the_hosts_it_may_schedule_on() -> None:
    client = PSchedulerClient("https://Base.example/pscheduler", {"two.example", "One.example"})
    assert client.hosts == ["base.example", "one.example", "two.example"]


@pytest.mark.asyncio
async def test_tool_lists_the_hosts_tests_can_be_scheduled_from(server_env) -> None:
    async with Client(fastmcp_server.mcp) as client:
        result = await client.call_tool("list_pscheduler_hosts", {})
    assert json.loads(result.content[0].text) == {
        "hosts": ["base.example", "one.example", "two.example"]
    }


@pytest.mark.asyncio
async def test_tool_descriptions_say_where_tests_can_be_scheduled_from(server_env) -> None:
    """A model must not go looking for source hosts with the lookup tools."""
    async with Client(fastmcp_server.mcp) as client:
        tools = {tool.name: tool.description for tool in await client.list_tools()}
    for name in SCHEDULE_TOOLS:
        assert "list_pscheduler_hosts" in tools[name], name
    for name in LOOKUP_TOOLS:
        assert "destination" in tools[name], name
        assert "list_pscheduler_hosts" in tools[name], name
    assert "list_pscheduler_hosts" in fastmcp_server.mcp.instructions


@pytest.mark.asyncio
async def test_refusing_a_host_names_the_tool_that_lists_the_allowed_ones() -> None:
    client = PSchedulerClient("https://base.example/pscheduler")
    with pytest.raises(ValueError, match="not an allowed pScheduler host.*list_pscheduler_hosts"):
        await client.schedule_latency_test("other.example", "dest.example")
    await client.close()
