import httpx
import pytest

from health_monitor import HealthMonitor, HealthStatus


@pytest.mark.parametrize(
    "status_code, expected_status",
    [
        (200, HealthStatus.HEALTHY),
        (503, HealthStatus.UNHEALTHY),
        (500, HealthStatus.UNHEALTHY),
        (404, HealthStatus.UNHEALTHY),
        (302, HealthStatus.UNHEALTHY),
    ]
)
def test_health_response(status_code, expected_status):

    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/health"

        return httpx.Response(status_code)

    transport = httpx.MockTransport(handler)

    monitor = HealthMonitor("http://mock-vllm:8000")

    with httpx.Client(transport=transport) as client:
        result = monitor.check(client)

    assert result.status == expected_status
    assert result.status_code == status_code


def test_health_timeout():

    def handler(request):
        raise httpx.ReadTimeout(
            "Simulated timeout",
            request=request
        )

    transport = httpx.MockTransport(handler)

    monitor = HealthMonitor("http://mock-vllm:8000")

    with httpx.Client(transport=transport) as client:
        result = monitor.check(client)

    assert result.status == HealthStatus.TIMEOUT
    assert result.status_code is None


def test_health_connection_failure():

    def handler(request):
        raise httpx.ConnectError(
            "Simulated connection failure",
            request=request
        )

    transport = httpx.MockTransport(handler)

    monitor = HealthMonitor("http://mock-vllm:8000")

    with httpx.Client(transport=transport) as client:
        result = monitor.check(client)

    assert result.status == HealthStatus.UNREACHABLE
    assert result.status_code is None