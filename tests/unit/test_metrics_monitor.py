from dataclasses import asdict

import httpx
import pytest

from metrics_monitor import MetricsMonitor, MetricsStatus


BASE_URL = "http://mock-vllm:8000"


@pytest.fixture
def monitor():
    return MetricsMonitor(BASE_URL)


def metrics_text(
    running=2,
    waiting=1,
    tokens=100,
    successful=5
):
    return (
        "# TYPE vllm:num_requests_running gauge\n"
        f"vllm:num_requests_running {running}\n"
        "# TYPE vllm:num_requests_waiting gauge\n"
        f"vllm:num_requests_waiting {waiting}\n"
        "# TYPE vllm:generation_tokens_total counter\n"
        f"vllm:generation_tokens_total {tokens}\n"
        "# TYPE vllm:request_success_total counter\n"
        f"vllm:request_success_total {successful}\n"
    )


def collect(monitor, content, status_code=200):

    def handler(request):

        assert request.method == "GET"
        assert str(request.url) == f"{BASE_URL}/metrics"

        return httpx.Response(
            status_code,
            content=content
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler)
    ) as client:

        return monitor.collect(client)


def test_collect_operational_metrics(monitor):

    result = collect(monitor, metrics_text())

    assert result.status == MetricsStatus.AVAILABLE

    snapshot = result.snapshot

    assert snapshot.requests_running == 2
    assert snapshot.requests_waiting == 1
    assert snapshot.generation_tokens_total == 100
    assert snapshot.request_success_total == 5


def test_idle_service_metrics(monitor):

    result = collect(
        monitor,
        metrics_text(0, 0, 0, 0)
    )

    assert result.status == MetricsStatus.AVAILABLE
    assert result.snapshot.requests_running == 0
    assert result.snapshot.requests_waiting == 0


def test_first_sample_establishes_baseline(monitor):

    result = collect(monitor, metrics_text())

    assert result.comparable is False
    assert result.counter_reset is False


def test_generation_progress(monitor):

    collect(monitor, metrics_text(tokens=100))

    result = collect(
        monitor,
        metrics_text(tokens=150)
    )

    assert result.comparable is True
    assert result.counter_reset is False
    assert result.snapshot.generation_tokens_total == 150


def test_successful_request_progress(monitor):

    collect(monitor, metrics_text(successful=5))

    result = collect(
        monitor,
        metrics_text(successful=6)
    )

    assert result.comparable is True
    assert result.snapshot.request_success_total == 6


def test_unchanged_counters_are_valid(monitor):

    collect(monitor, metrics_text())

    result = collect(monitor, metrics_text())

    assert result.status == MetricsStatus.AVAILABLE
    assert result.comparable is True
    assert result.counter_reset is False


@pytest.mark.parametrize(
    "missing_metric",
    [
        "vllm:num_requests_running",
        "vllm:num_requests_waiting",
        "vllm:generation_tokens_total",
        "vllm:request_success_total"
    ]
)
def test_missing_required_metric(monitor, missing_metric):

    content = "\n".join(
        line
        for line in metrics_text().splitlines()
        if missing_metric not in line
    ) + "\n"

    result = collect(monitor, content)

    assert result.status == MetricsStatus.MISSING
    assert result.snapshot is None
    assert result.comparable is False


@pytest.mark.parametrize(
    "invalid_value",
    [
        "-1",
        "NaN",
        "+Inf",
        "-Inf",
        "invalid"
    ]
)
def test_invalid_metric_values(monitor, invalid_value):

    result = collect(
        monitor,
        metrics_text(tokens=invalid_value)
    )

    assert result.status == MetricsStatus.MALFORMED
    assert result.snapshot is None


def test_empty_response(monitor):

    result = collect(monitor, "")

    assert result.status == MetricsStatus.MISSING


def test_invalid_utf8(monitor):

    result = collect(monitor, b"\xff\xfe")

    assert result.status == MetricsStatus.MALFORMED


def test_unexpected_metric_type(monitor):

    content = metrics_text().replace(
        "# TYPE vllm:generation_tokens_total counter",
        "# TYPE vllm:generation_tokens_total gauge"
    )

    result = collect(monitor, content)

    assert result.status == MetricsStatus.MALFORMED


def test_duplicate_metric_series(monitor):

    content = metrics_text() + (
        "vllm:num_requests_running 10\n"
    )

    result = collect(monitor, content)

    assert result.status == MetricsStatus.MALFORMED


def test_unrelated_metrics_are_ignored(monitor):

    content = metrics_text() + (
        "# TYPE unrelated_metric gauge\n"
        'unrelated_metric{source="private"} 100\n'
    )

    result = collect(monitor, content)

    assert result.status == MetricsStatus.AVAILABLE
    assert result.snapshot.generation_tokens_total == 100


def test_labelled_metrics_are_aggregated(monitor):

    content = """
# TYPE vllm:num_requests_running gauge
vllm:num_requests_running{model_name="model-a"} 2
vllm:num_requests_running{model_name="model-b"} 3
# TYPE vllm:num_requests_waiting gauge
vllm:num_requests_waiting{model_name="model-a"} 1
vllm:num_requests_waiting{model_name="model-b"} 2
# TYPE vllm:generation_tokens_total counter
vllm:generation_tokens_total{model_name="model-a"} 100
vllm:generation_tokens_total{model_name="model-b"} 200
# TYPE vllm:request_success_total counter
vllm:request_success_total{finished_reason="stop"} 5
vllm:request_success_total{finished_reason="length"} 2
"""

    result = collect(monitor, content)

    assert result.status == MetricsStatus.AVAILABLE

    assert result.snapshot.requests_running == 5
    assert result.snapshot.requests_waiting == 3
    assert result.snapshot.generation_tokens_total == 300
    assert result.snapshot.request_success_total == 7


def test_generation_counter_reset(monitor):

    collect(monitor, metrics_text(tokens=100))

    result = collect(
        monitor,
        metrics_text(tokens=0)
    )

    assert result.status == MetricsStatus.AVAILABLE
    assert result.counter_reset is True
    assert result.comparable is False


def test_successful_request_counter_reset(monitor):

    collect(monitor, metrics_text(successful=10))

    result = collect(
        monitor,
        metrics_text(successful=0)
    )

    assert result.counter_reset is True
    assert result.comparable is False


def test_monitoring_continues_after_counter_reset(monitor):

    collect(monitor, metrics_text(tokens=100))
    collect(monitor, metrics_text(tokens=0))

    result = collect(
        monitor,
        metrics_text(tokens=20)
    )

    assert result.counter_reset is False
    assert result.comparable is True


def test_individual_counter_reset_is_not_hidden_by_aggregation(
    monitor
):

    first = (
        "# TYPE vllm:generation_tokens_total counter\n"
        'vllm:generation_tokens_total{model="a"} 100\n'
        'vllm:generation_tokens_total{model="b"} 50\n'
    )

    second = (
        "# TYPE vllm:generation_tokens_total counter\n"
        'vllm:generation_tokens_total{model="a"} 0\n'
        'vllm:generation_tokens_total{model="b"} 300\n'
    )

    original = (
        "# TYPE vllm:generation_tokens_total counter\n"
        "vllm:generation_tokens_total 100\n"
    )

    collect(
        monitor,
        metrics_text().replace(original, first)
    )

    result = collect(
        monitor,
        metrics_text().replace(original, second)
    )

    assert result.snapshot.generation_tokens_total == 300
    assert result.counter_reset is True
    assert result.comparable is False


def test_changed_labels_establish_new_baseline(monitor):

    first = metrics_text().replace(
        "vllm:generation_tokens_total 100",
        'vllm:generation_tokens_total{model="a"} 100'
    )

    second = metrics_text().replace(
        "vllm:generation_tokens_total 100",
        'vllm:generation_tokens_total{model="b"} 100'
    )

    collect(monitor, first)

    result = collect(monitor, second)

    assert result.status == MetricsStatus.AVAILABLE
    assert result.comparable is False


@pytest.mark.parametrize("status_code", [301, 404, 500, 503])
def test_http_errors(monitor, status_code):

    result = collect(
        monitor,
        metrics_text(),
        status_code=status_code
    )

    assert result.status == MetricsStatus.HTTP_ERROR
    assert result.snapshot is None


def test_timeout(monitor):

    def handler(request):
        raise httpx.ReadTimeout(
            "Simulated timeout",
            request=request
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler)
    ) as client:

        result = monitor.collect(client)

    assert result.status == MetricsStatus.TIMEOUT
    assert result.snapshot is None


def test_connection_error(monitor):

    def handler(request):
        raise httpx.ConnectError(
            "Simulated connection failure",
            request=request
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler)
    ) as client:

        result = monitor.collect(client)

    assert result.status == MetricsStatus.UNREACHABLE
    assert result.snapshot is None


def test_recovery_after_failed_collection(monitor):

    collect(monitor, metrics_text())

    failure = collect(
        monitor,
        "",
        status_code=503
    )

    assert failure.status == MetricsStatus.HTTP_ERROR

    recovered = collect(monitor, metrics_text())

    assert recovered.status == MetricsStatus.AVAILABLE
    assert recovered.comparable is False

    next_result = collect(monitor, metrics_text())

    assert next_result.comparable is True


def test_oversized_metrics_response(monitor):

    monitor.MAX_RESPONSE_BYTES = 32

    result = collect(monitor, metrics_text())

    assert result.status == MetricsStatus.TOO_LARGE
    assert result.snapshot is None


def test_metric_series_limit(monitor):

    monitor.MAX_SERIES = 3

    result = collect(monitor, metrics_text())

    assert result.status == MetricsStatus.MALFORMED


def test_confidential_labels_are_not_exposed_in_result(monitor):

    content = metrics_text().replace(
        "vllm:generation_tokens_total 100",
        'vllm:generation_tokens_total'
        '{model_name="CONFIDENTIAL_CLIENT_TEST"} 100'
    )

    result = collect(monitor, content)

    assert result.status == MetricsStatus.AVAILABLE

    assert "CONFIDENTIAL_CLIENT_TEST" not in repr(result)

    assert set(asdict(result.snapshot).keys()) == {
        "requests_running",
        "requests_waiting",
        "generation_tokens_total",
        "request_success_total",
        "sampled_at"
    }