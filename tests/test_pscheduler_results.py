"""Tests for retrieving pScheduler results without a live service."""

from contextlib import asynccontextmanager
from typing import AsyncIterator, Callable, List

import httpx
import pytest

from perfsonar_mcp.pscheduler import PSchedulerClient
from perfsonar_mcp.types import PSchedulerTaskRequest, PSchedulerTestSpec


@asynccontextmanager
async def mocked_scheduler(
    handler: Callable[[httpx.Request], httpx.Response],
) -> AsyncIterator[PSchedulerClient]:
    """Provide a scheduler client backed by an in-memory HTTP transport."""
    client = PSchedulerClient("https://scheduler.example/pscheduler")
    await client.client.aclose()
    client.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        yield client
    finally:
        await client.close()


@pytest.mark.parametrize(
    ("status_code", "body"),
    [(404, None), (200, []), (200, {"runs": []})],
)
@pytest.mark.asyncio
async def test_task_without_runs_has_no_result(
    status_code: int, body: object
) -> None:
    """A missing or empty run list means the task has no result yet."""
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(status_code, json=body)

    async with mocked_scheduler(handler) as client:
        result = await client.get_result("/tasks/task-1")

    assert result is None
    assert requests == ["https://scheduler.example/pscheduler/tasks/task-1/runs"]


@pytest.mark.asyncio
async def test_task_result_uses_latest_run_with_embedded_result() -> None:
    """Resolve the latest run and accept a result even if state is running."""
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path.endswith("/tasks/task-1/runs"):
            return httpx.Response(
                200,
                json={"runs": ["/runs/old", "/runs/latest"]},
            )
        assert request.url.path == "/pscheduler/runs/latest"
        return httpx.Response(
            200,
            json={
                "state": "running",
                "result": {"succeeded": True, "result": {"value": 42}},
            },
        )

    async with mocked_scheduler(handler) as client:
        result = await client.get_result("/tasks/task-1")

    assert result is not None
    assert result.succeeded is True
    assert result.result == {"value": 42}
    assert requests == [
        "https://scheduler.example/pscheduler/tasks/task-1/runs",
        "https://scheduler.example/pscheduler/runs/latest",
    ]


@pytest.mark.asyncio
async def test_running_run_without_result_does_not_fetch_result_endpoint() -> None:
    """A running run without an embedded result is not ready."""
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"state": "running"})

    async with mocked_scheduler(handler) as client:
        result = await client.get_result("/runs/run-1")

    assert result is None
    assert requests == ["https://scheduler.example/pscheduler/runs/run-1"]


@pytest.mark.parametrize("status_code", [202, 404])
@pytest.mark.asyncio
async def test_finished_run_without_available_result(
    status_code: int,
) -> None:
    """A finished run can still have an unavailable result endpoint."""
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path.endswith("/result"):
            return httpx.Response(status_code)
        return httpx.Response(200, json={"state": "finished"})

    async with mocked_scheduler(handler) as client:
        result = await client.get_result("/runs/run-1")

    assert result is None
    assert requests == [
        "https://scheduler.example/pscheduler/runs/run-1",
        "https://scheduler.example/pscheduler/runs/run-1/result",
    ]


@pytest.mark.asyncio
async def test_result_endpoint_server_error_is_reported() -> None:
    """A server error is not mistaken for a result that is not ready."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/result"):
            return httpx.Response(500, text="server error")
        return httpx.Response(200, json={"state": "finished"})

    async with mocked_scheduler(handler) as client:
        with pytest.raises(Exception, match="Failed to get test result: 500"):
            await client.get_result("/runs/run-1")


@pytest.mark.parametrize(
    "url",
    [
        "http://scheduler.example/pscheduler/runs/1",
        "https://scheduler.example:8443/pscheduler/runs/1",
        "https://evil.example/pscheduler/runs/1",
        "https://evil.example/pscheduler/tasks/1",
        "https://scheduler.example.evil.example/pscheduler/runs/1",
        "https://scheduler.example@evil.example/pscheduler/runs/1",
        "https://user@scheduler.example/pscheduler/runs/1",
        "//evil.example/pscheduler/runs/1",
        "ftp://scheduler.example/pscheduler/runs/1",
        "https://scheduler.example/admin",
        "/../admin",
        "/%2e%2e/admin",
        "/%252e%252e/admin",
        "/runs%2f..%2fadmin",
        "/runs/1%00",
        "/runs/1%3fnext=evil",
        "/runs/1?next=https://evil.example",
        "/runs/1#fragment",
        "/runs/1\\@evil.example",
        "\nhttps://scheduler.example/pscheduler/runs/1",
    ],
)
@pytest.mark.parametrize("method", ["get_run_status", "get_result"])
@pytest.mark.asyncio
async def test_untrusted_urls_are_rejected_without_requests(url: str, method: str) -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"state": "running"})

    async with mocked_scheduler(handler) as client:
        with pytest.raises(ValueError, match="pScheduler URL"):
            await getattr(client, method)(url)
    assert requests == []


@pytest.mark.asyncio
async def test_untrusted_run_from_task_is_rejected() -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json=["https://evil.example/runs/1"])

    async with mocked_scheduler(handler) as client:
        with pytest.raises(ValueError, match="pScheduler URL"):
            await client.get_result("/tasks/task-1")
    assert requests == ["https://scheduler.example/pscheduler/tasks/task-1/runs"]


@pytest.mark.parametrize("url", ["/runs/1", "https://SCHEDULER.example:443/pscheduler/runs/1"])
@pytest.mark.asyncio
async def test_trusted_run_status_urls(url: str) -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"state": "running"})

    async with mocked_scheduler(handler) as client:
        status = await client.get_run_status(url)
    assert status.state == "running"
    assert requests == ["https://scheduler.example/pscheduler/runs/1"]


@pytest.mark.parametrize("url", ["/runs/1", "/tasks/task-1"])
@pytest.mark.asyncio
async def test_redirect_is_not_followed(url: str) -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/"})

    async with mocked_scheduler(handler) as client:
        client.client.follow_redirects = True
        with pytest.raises(Exception, match="302"):
            await client.get_result(url)
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_result_endpoint_redirect_is_not_followed() -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path.endswith("/result"):
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/"})
        return httpx.Response(200, json={"state": "finished"})

    async with mocked_scheduler(handler) as client:
        client.client.follow_redirects = True
        with pytest.raises(Exception, match="Failed to get test result: 302"):
            await client.get_result("/runs/run-1")
    assert requests == [
        "https://scheduler.example/pscheduler/runs/run-1",
        "https://scheduler.example/pscheduler/runs/run-1/result",
    ]


# A latency run in the shape pScheduler returns, with example values.
LATENCY_RESULT = {
    "schema": 1,
    "succeeded": True,
    "packets-lost": 0,
    "packets-sent": 100,
    "histogram-ttl": {"255": 100},
    "max-clock-error": 0.5,
    "packets-received": 100,
    "histogram-latency": {"10.1": 60, "10.2": 40},
    "packets-reordered": 0,
    "packets-duplicated": 0,
}
RUN_HREF = "https://scheduler.example/pscheduler/tasks/task-1/runs/run-1"
LATENCY_RUN = {
    "added": "2026-01-01T00:00:12+00:00",
    "state": "finished",
    "errors": None,
    "result": LATENCY_RESULT,
    "duration": "PT15S",
    "end-time": "2026-01-01T00:00:45+00:00",
    "priority": None,
    "start-time": "2026-01-01T00:00:30+00:00",
    "limit-diags": "Proposal meets limits",
    "participant": 0,
    "result-full": [LATENCY_RESULT],
    "participants": ["scheduler.example"],
    "result-merged": LATENCY_RESULT,
    "state-display": "Finished",
    "participant-data": {},
    "participant-data-full": [{}],
    "href": RUN_HREF,
    "task-href": "https://scheduler.example/pscheduler/tasks/task-1",
    "result-href": f"{RUN_HREF}/result",
}


@pytest.mark.asyncio
async def test_result_keeps_the_measurements_of_a_run() -> None:
    """pScheduler results are flat; every measurement must survive."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=LATENCY_RUN)

    async with mocked_scheduler(handler) as client:
        result = await client.get_result(RUN_HREF)

    assert result is not None
    assert result.model_dump(exclude_none=True) == LATENCY_RESULT


@pytest.mark.asyncio
async def test_result_endpoint_keeps_the_measurements() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/result"):
            return httpx.Response(200, json=LATENCY_RESULT)
        return httpx.Response(200, json={"state": "finished"})

    async with mocked_scheduler(handler) as client:
        result = await client.get_result(RUN_HREF)

    assert result is not None
    assert result.model_dump(exclude_none=True) == LATENCY_RESULT


@pytest.mark.asyncio
async def test_result_prefers_the_merged_result() -> None:
    """With two participants, "result" is only the lead's half."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "state": "finished",
                "result": {"succeeded": True, "half": "lead"},
                "result-merged": {"succeeded": True, "throughput-bits": 9e9},
            },
        )

    async with mocked_scheduler(handler) as client:
        result = await client.get_result(RUN_HREF)

    assert result is not None
    assert result.model_dump(exclude_none=True) == {"succeeded": True, "throughput-bits": 9e9}


@pytest.mark.asyncio
async def test_status_of_a_task_url_is_the_status_of_its_latest_run() -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path.endswith("/tasks/task-1/runs"):
            return httpx.Response(200, json=["/runs/old", RUN_HREF])
        return httpx.Response(200, json=LATENCY_RUN)

    async with mocked_scheduler(handler) as client:
        status = await client.get_run_status("/tasks/task-1")

    assert status is not None
    assert status.state == "finished"
    assert status.run == RUN_HREF
    assert status.start_time == "2026-01-01T00:00:30+00:00"
    assert requests == ["https://scheduler.example/pscheduler/tasks/task-1/runs", RUN_HREF]


@pytest.mark.asyncio
async def test_status_of_a_task_without_runs_is_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    async with mocked_scheduler(handler) as client:
        assert await client.get_run_status("/tasks/task-1") is None


@pytest.mark.asyncio
async def test_status_of_a_run_that_never_started_says_why() -> None:
    errors = "Gave up after too many scheduling conflicts"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"state": "nonstart", "errors": errors})

    async with mocked_scheduler(handler) as client:
        status = await client.get_run_status(RUN_HREF)

    assert status.model_dump(by_alias=True)["errors"] == errors


def latency_task() -> PSchedulerTaskRequest:
    return PSchedulerTaskRequest(
        test=PSchedulerTestSpec(type="latency", spec={"dest": "dest.example"})
    )


@pytest.mark.asyncio
async def test_created_task_reports_its_first_run() -> None:
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(f"{request.method} {request.url}")
        if request.method == "POST":
            return httpx.Response(200, json="https://scheduler.example/pscheduler/tasks/task-1")
        return httpx.Response(200, json=LATENCY_RUN)

    async with mocked_scheduler(handler) as client:
        created = await client.create_task(latency_task())

    assert created.model_dump(by_alias=True, exclude_none=True) == {
        "task": "https://scheduler.example/pscheduler/tasks/task-1",
        "run": RUN_HREF,
        "start-time": "2026-01-01T00:00:30+00:00",
        "end-time": "2026-01-01T00:00:45+00:00",
    }
    assert requests == [
        "POST https://scheduler.example/pscheduler/tasks",
        "GET https://scheduler.example/pscheduler/tasks/task-1/runs/first",
    ]


@pytest.mark.parametrize("failure", [httpx.Response(404), httpx.ReadTimeout("slow")])
@pytest.mark.asyncio
async def test_created_task_without_a_run_yet_reports_the_task_alone(failure) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json="https://scheduler.example/pscheduler/tasks/task-1")
        if isinstance(failure, Exception):
            raise failure
        return failure

    async with mocked_scheduler(handler) as client:
        created = await client.create_task(latency_task())

    assert created.model_dump(by_alias=True, exclude_none=True) == {
        "task": "https://scheduler.example/pscheduler/tasks/task-1"
    }


@pytest.mark.asyncio
async def test_result_of_a_run_that_never_started_is_a_failure_that_says_why() -> None:
    """Such a run will never have a result, so "not completed yet" would mislead."""
    errors = "Gave up after too many scheduling conflicts."
    requests: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"state": "nonstart", "errors": errors})

    async with mocked_scheduler(handler) as client:
        result = await client.get_result(RUN_HREF)

    assert result is not None
    assert result.model_dump(exclude_none=True) == {
        "succeeded": False,
        "state": "nonstart",
        "error": errors,
    }
    assert requests == [RUN_HREF]
