import httpx
import pytest

from docker_monitor import DockerMonitor
from docker_models import (
    DockerStatus,
    ContainerStatus,
    DockerEventAction
)


PROXY_URL = "http://docker-api-proxy:8080"

CONTAINER_ID = "a" * 64


def valid_state(**overrides):
    state = {
        "container_id": CONTAINER_ID,
        "container_name": "mock-vllm",
        "status": "running",
        "running": True,
        "restarting": False,
        "oom_killed": False,
        "exit_code": 0,
        "started_at": "2026-12-15T12:00:00Z",
        "finished_at": "0001-01-01T00:00:00Z",
        "restart_count": 0
    }

    state.update(overrides)

    return state


def valid_event(**overrides):
    event = {
        "container_id": CONTAINER_ID,
        "action": "start",
        "timestamp": 1797336000,
        "timestamp_nano": 1797336000000000000
    }

    event.update(overrides)

    return event


@pytest.fixture
def monitor():
    return DockerMonitor(PROXY_URL)


def create_client(handler):
    return httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=False
    )


# Container state validation


def test_running_container_state(monitor):

    with create_client(
        lambda request: httpx.Response(
            200, json=valid_state()
        )
    ) as client:

        status, state = monitor.get_state(client)

    assert status == DockerStatus.AVAILABLE
    assert state.container_id == CONTAINER_ID
    assert state.container_name == "mock-vllm"
    assert state.status == ContainerStatus.RUNNING
    assert state.running is True


def test_exited_container_state(monitor):

    payload = valid_state(
        status="exited",
        running=False,
        exit_code=1
    )

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        status, state = monitor.get_state(client)

    assert status == DockerStatus.AVAILABLE
    assert state.status == ContainerStatus.EXITED
    assert state.running is False
    assert state.exit_code == 1


def test_oom_state_is_collected(monitor):

    payload = valid_state(
        status="exited",
        running=False,
        oom_killed=True,
        exit_code=137
    )

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        status, state = monitor.get_state(client)

    assert status == DockerStatus.AVAILABLE
    assert state.oom_killed is True
    assert state.exit_code == 137


def test_restart_information_is_collected(monitor):

    payload = valid_state(
        status="restarting",
        running=True,
        restarting=True,
        restart_count=3
    )

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        status, state = monitor.get_state(client)

    assert status == DockerStatus.AVAILABLE
    assert state.restarting is True
    assert state.restart_count == 3


@pytest.mark.parametrize(
    "overrides",
    [
        {"container_name": "sidecar-monitor"},
        {"container_id": "invalid-id"},
        {"status": "unknown"},
        {"running": "true"},
        {"exit_code": "137"},
        {"restart_count": -1},
        {"oom_killed": None},
        {"unexpected_field": "confidential"}
    ]
)
def test_invalid_container_state_is_rejected(
    monitor, overrides
):

    with create_client(
        lambda request: httpx.Response(
            200, json=valid_state(**overrides)
        )
    ) as client:

        status, state = monitor.get_state(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert state is None


def test_missing_state_field_is_rejected(monitor):

    payload = valid_state()
    del payload["exit_code"]

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        status, state = monitor.get_state(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert state is None


# HTTP and connection failures


@pytest.mark.parametrize(
    "status_code,expected",
    [
        (404, DockerStatus.NOT_FOUND),
        (403, DockerStatus.API_ERROR),
        (500, DockerStatus.API_ERROR),
        (503, DockerStatus.API_ERROR),
        (302, DockerStatus.API_ERROR)
    ]
)
def test_http_error_handling(
    monitor, status_code, expected
):

    with create_client(
        lambda request: httpx.Response(status_code)
    ) as client:

        status, state = monitor.get_state(client)

    assert status == expected
    assert state is None


def test_connection_timeout(monitor):

    def handler(request):
        raise httpx.ReadTimeout(
            "Simulated timeout",
            request=request
        )

    with create_client(handler) as client:
        status, state = monitor.get_state(client)

    assert status == DockerStatus.TIMEOUT
    assert state is None


def test_connection_failure(monitor):

    def handler(request):
        raise httpx.ConnectError(
            "Simulated connection failure",
            request=request
        )

    with create_client(handler) as client:
        status, state = monitor.get_state(client)

    assert status == DockerStatus.UNREACHABLE
    assert state is None


def test_invalid_json_is_rejected(monitor):

    with create_client(
        lambda request: httpx.Response(
            200, content=b"invalid JSON"
        )
    ) as client:

        status, state = monitor.get_state(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert state is None


def test_oversized_response_is_rejected(monitor):

    payload = b"x" * (
        monitor.MAX_RESPONSE_BYTES + 1
    )

    with create_client(
        lambda request: httpx.Response(
            200, content=payload
        )
    ) as client:

        status, state = monitor.get_state(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert state is None


# Docker lifecycle events


@pytest.mark.parametrize(
    "action",
    [
        "create",
        "start",
        "stop",
        "die",
        "kill",
        "oom",
        "restart",
        "destroy"
    ]
)
def test_allowed_lifecycle_events(monitor, action):

    with create_client(
        lambda request: httpx.Response(
            200,
            json=[valid_event(action=action)]
        )
    ) as client:

        status, events = monitor.get_events(client)

    assert status == DockerStatus.AVAILABLE
    assert len(events) == 1
    assert events[0].action == DockerEventAction(action)


@pytest.mark.parametrize(
    "overrides",
    [
        {"action": "exec_create"},
        {"container_id": "invalid-id"},
        {"timestamp": -1},
        {"timestamp_nano": "invalid"},
        {"unexpected_field": "confidential"}
    ]
)
def test_invalid_events_are_rejected(
    monitor, overrides
):

    with create_client(
        lambda request: httpx.Response(
            200,
            json=[valid_event(**overrides)]
        )
    ) as client:

        status, events = monitor.get_events(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert events == ()


def test_empty_event_list(monitor):

    with create_client(
        lambda request: httpx.Response(
            200, json=[]
        )
    ) as client:

        status, events = monitor.get_events(client)

    assert status == DockerStatus.AVAILABLE
    assert events == ()


def test_duplicate_events_are_ignored(monitor):

    payload = [valid_event()]

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        first_status, first_events = (
            monitor.get_events(client)
        )

        second_status, second_events = (
            monitor.get_events(client)
        )

    assert first_status == DockerStatus.AVAILABLE
    assert second_status == DockerStatus.AVAILABLE

    assert len(first_events) == 1
    assert second_events == ()


def test_events_are_sorted_chronologically(monitor):

    payload = [
        valid_event(
            action="start",
            timestamp_nano=200
        ),
        valid_event(
            action="die",
            timestamp_nano=100
        )
    ]

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        status, events = monitor.get_events(client)

    assert status == DockerStatus.AVAILABLE
    assert events[0].action == DockerEventAction.DIE
    assert events[1].action == DockerEventAction.START


def test_event_count_limit(monitor):

    payload = [
        valid_event(timestamp_nano=i)
        for i in range(monitor.MAX_EVENTS + 1)
    ]

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        status, events = monitor.get_events(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert events == ()


def test_event_history_is_bounded(monitor):

    monitor.MAX_TRACKED_EVENTS = 3

    payload = [
        valid_event(timestamp_nano=i)
        for i in range(5)
    ]

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        status, events = monitor.get_events(client)

    assert status == DockerStatus.AVAILABLE
    assert len(events) == 5
    assert len(monitor.seen_events) == 3


def test_recreated_container_events_are_preserved(
    monitor
):

    payload = [
        valid_event(
            action="destroy",
            timestamp_nano=100
        ),
        valid_event(
            container_id="b" * 64,
            action="create",
            timestamp_nano=200
        )
    ]

    with create_client(
        lambda request: httpx.Response(
            200, json=payload
        )
    ) as client:

        status, events = monitor.get_events(client)

    assert status == DockerStatus.AVAILABLE
    assert len(events) == 2

    assert events[0].container_id == "a" * 64
    assert events[1].container_id == "b" * 64


# Independent endpoint results and recovery


def test_state_and_events_are_collected(monitor):

    def handler(request):

        if request.url.path == "/state":
            return httpx.Response(
                200, json=valid_state()
            )

        return httpx.Response(
            200, json=[valid_event()]
        )

    with create_client(handler) as client:
        result = monitor.collect(client)

    assert result.state_status == DockerStatus.AVAILABLE
    assert result.events_status == DockerStatus.AVAILABLE
    assert result.state is not None
    assert len(result.events) == 1


def test_events_remain_available_when_state_is_missing(
    monitor
):

    def handler(request):

        if request.url.path == "/state":
            return httpx.Response(404)

        return httpx.Response(
            200,
            json=[valid_event(action="destroy")]
        )

    with create_client(handler) as client:
        result = monitor.collect(client)

    assert result.state_status == DockerStatus.NOT_FOUND
    assert result.events_status == DockerStatus.AVAILABLE
    assert result.state is None
    assert len(result.events) == 1


def test_state_remains_available_when_events_fail(
    monitor
):

    def handler(request):

        if request.url.path == "/events":
            return httpx.Response(503)

        return httpx.Response(
            200, json=valid_state()
        )

    with create_client(handler) as client:
        result = monitor.collect(client)

    assert result.state_status == DockerStatus.AVAILABLE
    assert result.events_status == DockerStatus.API_ERROR
    assert result.state is not None
    assert result.events == ()


def test_monitoring_recovers_after_connection_failure(
    monitor
):

    def unavailable(request):
        raise httpx.ConnectError(
            "Simulated interruption",
            request=request
        )

    with create_client(unavailable) as client:
        failed = monitor.collect(client)

    assert failed.state_status == DockerStatus.UNREACHABLE
    assert failed.events_status == DockerStatus.UNREACHABLE

    def available(request):

        if request.url.path == "/state":
            return httpx.Response(
                200, json=valid_state()
            )

        return httpx.Response(
            200, json=[valid_event()]
        )

    with create_client(available) as client:
        recovered = monitor.collect(client)

    assert recovered.state_status == DockerStatus.AVAILABLE
    assert recovered.events_status == DockerStatus.AVAILABLE
    assert recovered.state is not None
    assert len(recovered.events) == 1