import httpx
import pytest

from config import MonitorConfig
from docker_monitor import DockerMonitor
from docker_models import DockerStatus


CONTAINER_ID = "a" * 64
PROXY_URL = "http://docker-api-proxy:8080"


@pytest.fixture
def monitor():

    return DockerMonitor(PROXY_URL)


def create_client(handler):

    return httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=False
    )


def test_valid_log_response(monitor):

    def handler(request):

        assert request.url.path == "/logs"

        return httpx.Response(
            200,
            json={
                "container_id": CONTAINER_ID,
                "logs": "Test message\n"
            }
        )

    with create_client(handler) as client:

        status, logs = monitor.get_logs(client)

    assert status == DockerStatus.AVAILABLE
    assert logs.container_id == CONTAINER_ID
    assert logs.logs == "Test message\n"


@pytest.mark.parametrize(
    "payload",
    [
        {"container_id": CONTAINER_ID},
        {"container_id": "invalid", "logs": "test"},
        {"container_id": CONTAINER_ID, "logs": 123},
        {
            "container_id": CONTAINER_ID,
            "logs": "test",
            "unexpected": "field"
        }
    ]
)
def test_invalid_log_response(monitor, payload):

    with create_client(
        lambda request: httpx.Response(
            200,
            json=payload
        )
    ) as client:

        status, logs = monitor.get_logs(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert logs is None


def test_oversized_response(monitor):

    with create_client(
        lambda request: httpx.Response(
            200,
            content=b"x" * (
                monitor.MAX_RESPONSE_BYTES + 1
            )
        )
    ) as client:

        status, logs = monitor.get_logs(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert logs is None


def test_oversized_log_bytes(monitor):

    with create_client(
        lambda request: httpx.Response(
            200,
            json={
                "container_id": CONTAINER_ID,
                "logs": "é" * 40000
            }
        )
    ) as client:

        status, logs = monitor.get_logs(client)

    assert status == DockerStatus.INVALID_RESPONSE
    assert logs is None


@pytest.mark.parametrize(
    "status_code, expected",
    [
        (404, DockerStatus.NOT_FOUND),
        (403, DockerStatus.API_ERROR),
        (503, DockerStatus.API_ERROR)
    ]
)
def test_log_api_errors(
    monitor,
    status_code,
    expected
):

    with create_client(
        lambda request: httpx.Response(status_code)
    ) as client:

        status, logs = monitor.get_logs(client)

    assert status == expected
    assert logs is None


def test_log_api_timeout(monitor):

    def handler(request):

        raise httpx.ReadTimeout(
            "Simulated timeout",
            request=request
        )

    with create_client(handler) as client:

        status, logs = monitor.get_logs(client)

    assert status == DockerStatus.TIMEOUT
    assert logs is None


def test_host_simulation_disabled_by_default(monkeypatch):

    monkeypatch.delenv(
        "ENABLE_SIMULATED_HOST_OOM",
        raising=False
    )

    config = MonitorConfig.from_env()

    assert config.simulated_host_oom_enabled is False


def test_enable_host_simulation(monkeypatch):

    monkeypatch.setenv(
        "ENABLE_SIMULATED_HOST_OOM",
        "true"
    )

    config = MonitorConfig.from_env()

    assert config.simulated_host_oom_enabled is True


def test_invalid_host_simulation_config(monkeypatch):

    monkeypatch.setenv(
        "ENABLE_SIMULATED_HOST_OOM",
        "invalid"
    )

    with pytest.raises(ValueError):

        MonitorConfig.from_env()