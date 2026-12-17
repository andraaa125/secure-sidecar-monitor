from datetime import datetime, timezone

import pytest

from oom_detector import OOMDetector
from alert_model import Alert

from alert_types import (
    FailureType,
    Severity,
    DetectionSource
)

from docker_models import (
    ContainerState,
    ContainerStatus,
    ContainerLogs,
    DockerEvent,
    DockerEventAction,
    DockerStatus,
    LifecycleResult
)


CONTAINER_ID = "a" * 64
BASE_TIME = 1800000000

HOST_MARKER = (
    "ERROR:    SIMULATED HOST OOM: System memory exhausted"
)


def timestamp(offset):

    return datetime.fromtimestamp(
        BASE_TIME + offset,
        tz=timezone.utc
    ).isoformat()


def create_state(
    oom_killed=True,
    exit_code=137,
    started_at=0,
    finished_at=5
):

    return ContainerState(
        container_id=CONTAINER_ID,
        container_name="mock-vllm",
        status=ContainerStatus.EXITED,
        running=False,
        restarting=False,
        oom_killed=oom_killed,
        exit_code=exit_code,
        started_at=timestamp(started_at),
        finished_at=timestamp(finished_at),
        restart_count=0
    )


def create_event(
    action=DockerEventAction.OOM,
    offset=5,
    exit_code=None
):

    return DockerEvent(
        container_id=CONTAINER_ID,
        action=action,
        timestamp=BASE_TIME + offset,
        timestamp_nano=(
            BASE_TIME + offset
        ) * 1_000_000_000,
        exit_code=exit_code
    )


def create_result(state=None, events=()):

    return LifecycleResult(
        state_status=(
            DockerStatus.AVAILABLE
            if state is not None
            else DockerStatus.UNREACHABLE
        ),
        events_status=DockerStatus.AVAILABLE,
        state=state,
        events=tuple(events)
    )


def create_logs(message):

    return ContainerLogs(
        container_id=CONTAINER_ID,
        logs=message
    )


@pytest.fixture
def detector():

    return OOMDetector(
        settlement_seconds=10,
        enable_simulated_host_oom=True,
        started_at_ns=BASE_TIME * 1_000_000_000
    )


def test_container_oom_using_docker_event(detector):

    result = create_result(
        events=[create_event()]
    )

    failures = detector.detect_container(
        result,
        now=5
    )

    assert len(failures) == 1

    assert (
        failures[0].failure_type
        == FailureType.CONTAINER_OOM
    )

    assert (
        failures[0].severity
        == Severity.CRITICAL
    )

    assert (
        failures[0].detection_source
        == DetectionSource.DOCKER_EVENT
    )


def test_oom_killed_state_fallback(detector):

    result = create_result(
        state=create_state()
    )

    assert detector.detect_container(
        result,
        now=5
    ) == ()

    failures = detector.detect_container(
        result,
        now=15
    )

    assert len(failures) == 1

    assert (
        failures[0].failure_type
        == FailureType.CONTAINER_OOM
    )

    assert (
        failures[0].detection_source
        == DetectionSource.DOCKER_INSPECT
    )


def test_event_and_state_create_one_alert(detector):

    result = create_result(
        create_state(),
        [create_event()]
    )

    assert len(
        detector.detect_container(result, now=5)
    ) == 1

    assert detector.detect_container(
        result,
        now=15
    ) == ()

    assert detector.detect_container(
        result,
        now=25
    ) == ()


def test_delayed_oom_event(detector):

    state = create_state()

    detector.detect_container(
        create_result(state),
        now=5
    )

    failures = detector.detect_container(
        create_result(
            state,
            [create_event()]
        ),
        now=10
    )

    assert len(failures) == 1

    assert (
        failures[0].detection_source
        == DetectionSource.DOCKER_EVENT
    )

    assert detector.detect_container(
        create_result(state),
        now=20
    ) == ()


def test_oom_event_after_inspect_alert(detector):

    state = create_state()

    detector.detect_container(
        create_result(state),
        now=5
    )

    assert len(
        detector.detect_container(
            create_result(state),
            now=15
        )
    ) == 1

    assert detector.detect_container(
        create_result(
            state,
            [create_event()]
        ),
        now=20
    ) == ()


@pytest.mark.parametrize(
    "exit_code",
    [0, 1, 137, 143]
)
def test_exit_code_alone_is_not_oom(
    detector,
    exit_code
):

    result = create_result(
        create_state(
            oom_killed=False,
            exit_code=exit_code
        ),
        [
            create_event(
                DockerEventAction.DIE,
                exit_code=exit_code
            )
        ]
    )

    assert detector.detect_container(
        result,
        now=5
    ) == ()

    assert detector.detect_container(
        result,
        now=15
    ) == ()


def test_historical_oom_is_ignored(detector):

    result = create_result(
        create_state(
            started_at=-20,
            finished_at=-10
        ),
        [
            create_event(offset=-10)
        ]
    )

    assert detector.detect_container(
        result,
        now=0
    ) == ()

    assert detector.detect_container(
        result,
        now=15
    ) == ()


def test_separate_oom_events(detector):

    first = create_result(
        events=[create_event(offset=5)]
    )

    second = create_result(
        events=[create_event(offset=20)]
    )

    assert len(
        detector.detect_container(first, now=5)
    ) == 1

    assert len(
        detector.detect_container(second, now=20)
    ) == 1


def test_host_simulation_disabled():

    detector = OOMDetector(
        started_at_ns=BASE_TIME * 1_000_000_000
    )

    logs = create_logs(
        f"{timestamp(5)} {HOST_MARKER}\n"
    )

    assert detector.detect_host(logs) == ()


def test_simulated_host_oom(detector):

    logs = create_logs(
        f"{timestamp(5)} {HOST_MARKER}\n"
    )

    failures = detector.detect_host(logs)

    assert len(failures) == 1

    assert (
        failures[0].failure_type
        == FailureType.HOST_OOM
    )

    assert (
        failures[0].severity
        == Severity.CRITICAL
    )

    assert (
        failures[0].detection_source
        == DetectionSource.SIMULATED_HOST_EVENT
    )


def test_host_oom_deduplication(detector):

    logs = create_logs(
        f"{timestamp(5)} {HOST_MARKER}\n"
    )

    assert len(detector.detect_host(logs)) == 1

    assert detector.detect_host(logs) == ()


def test_separate_host_signals(detector):

    logs = create_logs(
        f"{timestamp(5)} {HOST_MARKER}\n"
        f"{timestamp(6)} {HOST_MARKER}\n"
    )

    assert len(detector.detect_host(logs)) == 2

    assert detector.detect_host(logs) == ()


@pytest.mark.parametrize(
    "message",
    [
        f"{timestamp(-10)} {HOST_MARKER}\n",
        f"{timestamp(5)} {HOST_MARKER}",
        f"{timestamp(5)} INFO: Normal operation\n",
        f"{timestamp(5)} ERROR: CUDA out of memory\n",
        f"invalid-timestamp {HOST_MARKER}\n",
        f"{timestamp(5)} User input: {HOST_MARKER}\n"
    ]
)
def test_unrecognized_host_signals(
    detector,
    message
):

    assert detector.detect_host(
        create_logs(message)
    ) == ()


def test_host_alert_does_not_contain_raw_logs(detector):

    logs = create_logs(
        f"{timestamp(5)} INFO: CONFIDENTIAL_TEST_DATA\n"
        f"{timestamp(6)} {HOST_MARKER}\n"
    )

    failures = detector.detect_host(logs)

    assert len(failures) == 1

    alert = Alert.from_failure(
        service_id="mock-vllm",
        failure=failures[0]
    )

    payload = alert.to_json()

    assert "CONFIDENTIAL_TEST_DATA" not in payload
    assert HOST_MARKER not in payload

    assert set(alert.model_dump().keys()) == {
        "schema_version",
        "alert_id",
        "timestamp",
        "service_id",
        "failure_type",
        "severity",
        "detection_source"
    }