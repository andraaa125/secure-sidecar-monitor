import json
import subprocess
import time

import httpx
import pytest

from alert_model import Alert


pytestmark = pytest.mark.integration

BASE_URL = "http://127.0.0.1:8000"


def compose(*args):

    result = subprocess.run(
        ["docker", "compose", *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=30
    )

    return result.stdout


def monitor_logs():

    return compose(
        "logs",
        "--no-color",
        "monitor"
    )


def wait_for(predicate, timeout=30):

    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:

        result = predicate()

        if result:
            return result

        time.sleep(0.5)

    pytest.fail("Expected monitor behavior was not observed.")


def activate_mode(mode):

    response = httpx.post(
        f"{BASE_URL}/simulate/{mode}",
        timeout=5
    )

    response.raise_for_status()


def reset_service():

    response = httpx.post(
        f"{BASE_URL}/simulate/reset",
        timeout=5
    )

    response.raise_for_status()


def read_alerts():

    alerts = []

    for line in monitor_logs().splitlines():

        marker = "Structured alert: "

        if marker in line:

            payload = line.split(marker, 1)[1]

            alerts.append(json.loads(payload))

    return alerts


@pytest.fixture
def running_services():

    running = compose(
        "ps",
        "--status",
        "running",
        "--services"
    ).splitlines()

    assert "mock-vllm" in running
    assert "monitor" in running

    reset_service()

    # Start with a fresh monitor process and fresh logs.
    compose(
        "up",
        "-d",
        "--no-deps",
        "--force-recreate",
        "monitor"
    )

    try:

        wait_for(
            lambda: (
                "Health status: HEALTHY"
                in monitor_logs()
            )
        )

        yield

    finally:

        reset_service()


def test_monitor_detects_unavailability_and_recovers(
    running_services
):

    activate_mode("unavailable")

    wait_for(
        lambda: any(
            alert["failure_type"] == "SERVICE_UNAVAILABLE"
            for alert in read_alerts()
        )
    )

    # Allow multiple monitoring cycles.
    time.sleep(12)

    alerts = [
        alert for alert in read_alerts()
        if alert["failure_type"] == "SERVICE_UNAVAILABLE"
    ]

    assert len(alerts) == 1

    validated = Alert.model_validate_json(
        json.dumps(alerts[0])
    )

    assert validated.service_id.value == "mock-vllm"
    assert validated.severity.value == "WARNING"

    reset_service()

    wait_for(
        lambda: "Service recovered." in monitor_logs()
    )

    activate_mode("unavailable")

    wait_for(
        lambda: len([
            alert for alert in read_alerts()
            if alert["failure_type"] == "SERVICE_UNAVAILABLE"
        ]) == 2
    )

    repeated_alerts = [
        alert for alert in read_alerts()
        if alert["failure_type"] == "SERVICE_UNAVAILABLE"
    ]

    assert (
        repeated_alerts[0]["alert_id"]
        != repeated_alerts[1]["alert_id"]
    )


def test_monitor_detects_unresponsive_service(
    running_services
):

    activate_mode("unresponsive")

    wait_for(
        lambda: any(
            alert["failure_type"] == "SERVICE_UNRESPONSIVE"
            for alert in read_alerts()
        )
    )

    alerts = [
        alert for alert in read_alerts()
        if alert["failure_type"] == "SERVICE_UNRESPONSIVE"
    ]

    assert len(alerts) == 1

    validated = Alert.model_validate_json(
        json.dumps(alerts[0])
    )

    assert (
        validated.detection_source.value
        == "HTTP_HEALTH_CHECK"
    )

    reset_service()

    wait_for(
        lambda: "Service recovered." in monitor_logs()
    )