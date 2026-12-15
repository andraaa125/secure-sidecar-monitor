import json
import subprocess
import time

from datetime import datetime, timezone

import pytest


pytestmark = pytest.mark.integration


def run_command(*args):

    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=40,
        check=True
    )

    return result.stdout.strip()


def current_timestamp():

    return datetime.now(timezone.utc).isoformat()


def monitor_logs(since):

    return run_command(
        "docker", "compose", "logs",
        "--no-color",
        "--since", since,
        "monitor"
    )


def wait_for_log(message, since, timeout=40):

    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:

        logs = monitor_logs(since)

        if message in logs:
            return logs

        time.sleep(1)

    pytest.fail(
        f"Expected monitor message not found: {message}"
    )


def inspect_container(name):

    output = run_command(
        "docker", "inspect", name
    )

    return json.loads(output)[0]


@pytest.fixture
def running_services():

    run_command(
        "docker", "compose", "start",
        "mock-vllm", "docker-api-proxy", "monitor"
    )

    try:
        yield

    finally:

        run_command(
            "docker", "compose", "start",
            "mock-vllm", "docker-api-proxy", "monitor"
        )

        time.sleep(8)


def test_container_stop_and_start(running_services):

    since = current_timestamp()

    run_command(
        "docker", "compose", "stop", "mock-vllm"
    )

    wait_for_log(
        "Container state: exited",
        since
    )

    wait_for_log(
        "Docker lifecycle event: die",
        since
    )

    wait_for_log(
        "Health status: UNREACHABLE",
        since
    )

    stopped = inspect_container("mock-vllm")

    assert stopped["State"]["Running"] is False

    since = current_timestamp()

    run_command(
        "docker", "compose", "start", "mock-vllm"
    )

    wait_for_log(
        "Container state: running",
        since
    )

    wait_for_log(
        "Docker lifecycle event: start",
        since
    )

    wait_for_log(
        "Health status: HEALTHY | HTTP 200",
        since
    )

    running = inspect_container("mock-vllm")

    assert running["State"]["Running"] is True


def test_container_restart_event(running_services):

    before = inspect_container("mock-vllm")

    since = current_timestamp()

    run_command(
        "docker", "compose", "restart", "mock-vllm"
    )

    wait_for_log(
        "Docker lifecycle event: restart",
        since
    )

    wait_for_log(
        "Docker lifecycle event: start",
        since
    )

    after = inspect_container("mock-vllm")

    assert after["State"]["Running"] is True
    assert before["Id"] == after["Id"]

    assert (
        before["State"]["StartedAt"]
        != after["State"]["StartedAt"]
    )


def test_proxy_interruption_and_recovery(
    running_services
):

    before = inspect_container("sidecar-monitor")

    since = current_timestamp()

    run_command(
        "docker", "compose", "stop",
        "docker-api-proxy"
    )

    wait_for_log(
        "Docker state API: UNREACHABLE",
        since
    )

    wait_for_log(
        "Docker events API: UNREACHABLE",
        since
    )

    # Verify HTTP monitoring continues during the outage.
    outage_since = current_timestamp()

    wait_for_log(
        "Health status: HEALTHY | HTTP 200",
        outage_since
    )

    time.sleep(6)

    logs = monitor_logs(outage_since)

    assert logs.count(
        "Health status: HEALTHY | HTTP 200"
    ) >= 2

    assert (
        inspect_container("docker-api-proxy")
        ["State"]["Running"] is False
    )

    since = current_timestamp()

    run_command(
        "docker", "compose", "start",
        "docker-api-proxy"
    )

    wait_for_log(
        "Docker state API: AVAILABLE",
        since
    )

    wait_for_log(
        "Docker events API: AVAILABLE",
        since
    )

    wait_for_log(
        "Container state: running",
        since
    )

    after = inspect_container("sidecar-monitor")

    assert after["State"]["Running"] is True
    assert before["Id"] == after["Id"]

    assert (
        before["State"]["StartedAt"]
        == after["State"]["StartedAt"]
    )


def test_lifecycle_events_are_not_logged_repeatedly(
    running_services
):

    since = current_timestamp()

    run_command(
        "docker", "compose", "restart", "mock-vllm"
    )

    wait_for_log(
        "Docker lifecycle event: restart",
        since
    )

    # Allow multiple monitoring cycles.
    time.sleep(16)

    logs = monitor_logs(since)

    assert logs.count(
        "Docker lifecycle event: restart"
    ) == 1


def test_unrelated_container_events_are_ignored(
    running_services
):

    proxy = inspect_container("docker-api-proxy")

    since = current_timestamp()

    run_command(
        "docker", "compose", "restart",
        "docker-api-proxy"
    )

    time.sleep(20)

    logs = monitor_logs(since)

    lifecycle_lines = [
        line
        for line in logs.splitlines()
        if "Docker lifecycle event:" in line
    ]

    for line in lifecycle_lines:

        assert proxy["Id"][:12] not in line

    wait_for_log(
        "Health status: HEALTHY | HTTP 200",
        since
    )

    # Confirm the Docker collection path is working.
    output = run_command(
        "docker", "compose", "exec", "-T",
        "monitor", "python", "-c",
        "import httpx; "
        "r = httpx.get("
        "'http://docker-api-proxy:8080/events'); "
        "print(r.status_code)"
    )

    assert output == "200"