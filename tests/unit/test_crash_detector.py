from datetime import datetime, timezone

import pytest

from crash_detector import CrashDetector, TerminationType

from alert_types import DetectionSource, FailureType

from docker_models import (
    ContainerState,
    ContainerStatus,
    DockerEvent,
    DockerEventAction,
    DockerStatus,
    LifecycleResult
)


CONTAINER_ID = "a" * 64
BASE_TIME = 1800000000


def timestamp(offset):

    return datetime.fromtimestamp(
        BASE_TIME + offset,
        tz=timezone.utc
    ).isoformat()


def create_state(
    running=True,
    exit_code=0,
    oom_killed=False,
    started_at=0,
    finished_at=5
):

    return ContainerState(
        container_id=CONTAINER_ID,
        container_name="mock-vllm",
        status=(
            ContainerStatus.RUNNING
            if running
            else ContainerStatus.EXITED
        ),
        running=running,
        restarting=False,
        oom_killed=oom_killed,
        exit_code=exit_code,
        started_at=timestamp(started_at),
        finished_at=(
            "0001-01-01T00:00:00Z"
            if running
            else timestamp(finished_at)
        ),
        restart_count=0
    )


def create_event(action, offset, exit_code=None):

    return DockerEvent(
        container_id=CONTAINER_ID,
        action=action,
        timestamp=BASE_TIME + offset,
        timestamp_nano=(
            BASE_TIME + offset
        ) * 1_000_000_000,
        exit_code=exit_code
    )


def create_result(
    state=None,
    events=(),
    events_status=DockerStatus.AVAILABLE
):

    return LifecycleResult(
        state_status=(
            DockerStatus.AVAILABLE
            if state is not None
            else DockerStatus.UNREACHABLE
        ),
        events_status=events_status,
        state=state,
        events=tuple(events)
    )


@pytest.fixture
def detector():

    return CrashDetector(
        settlement_seconds=10,
        started_at_ns=BASE_TIME * 1_000_000_000
    )


def test_abnormal_container_exit(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    stopped = create_state(
        running=False,
        exit_code=1
    )

    die = create_event(
        DockerEventAction.DIE, 5, 1
    )

    detector.detect(
        create_result(stopped, [die]),
        now=5
    )

    results = detector.detect(
        create_result(stopped),
        now=15
    )

    assert len(results) == 1

    assert (
        results[0].classification
        == TerminationType.SERVICE_CRASH
    )

    assert (
        results[0].failure.failure_type
        == FailureType.SERVICE_CRASH
    )

    assert (
        results[0].failure.detection_source
        == DetectionSource.DOCKER_INSPECT
    )


def test_rapid_crash_and_restart(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    running = create_state(started_at=6)

    events = [
        create_event(DockerEventAction.DIE, 5, 1),
        create_event(DockerEventAction.START, 6)
    ]

    detector.detect(
        create_result(running, events),
        now=7
    )

    results = detector.detect(
        create_result(running),
        now=17
    )

    assert len(results) == 1

    assert (
        results[0].classification
        == TerminationType.SERVICE_CRASH
    )

    assert (
        results[0].failure.detection_source
        == DetectionSource.DOCKER_EVENT
    )


def test_duplicate_event_does_not_create_second_alert(detector):

    die = create_event(
        DockerEventAction.DIE, 5, 1
    )

    result = create_result(
        create_state(started_at=6),
        [die]
    )

    detector.detect(result, now=5)

    assert len(
        detector.detect(result, now=15)
    ) == 1

    assert detector.detect(result, now=25) == ()


def test_normal_shutdown(detector):

    events = [
        create_event(DockerEventAction.KILL, 4),
        create_event(DockerEventAction.DIE, 5, 0),
        create_event(DockerEventAction.STOP, 6)
    ]

    stopped = create_state(running=False)

    detector.detect(
        create_result(stopped, events),
        now=6
    )

    results = detector.detect(
        create_result(stopped),
        now=16
    )

    assert len(results) == 1

    assert (
        results[0].classification
        == TerminationType.NORMAL_SHUTDOWN
    )

    assert results[0].failure is None


def test_sigkill_is_not_classified_as_oom(detector):

    events = [
        create_event(DockerEventAction.KILL, 4),
        create_event(DockerEventAction.DIE, 5, 137)
    ]

    stopped = create_state(
        running=False,
        exit_code=137
    )

    detector.detect(
        create_result(stopped, events),
        now=5
    )

    results = detector.detect(
        create_result(stopped),
        now=15
    )

    assert (
        results[0].classification
        == TerminationType.UNKNOWN_TERMINATION
    )

    assert results[0].failure is None


def test_oom_is_not_classified_as_generic_crash(detector):

    events = [
        create_event(DockerEventAction.OOM, 4),
        create_event(DockerEventAction.DIE, 5, 137)
    ]

    stopped = create_state(
        running=False,
        exit_code=137,
        oom_killed=True
    )

    detector.detect(
        create_result(stopped, events),
        now=5
    )

    results = detector.detect(
        create_result(stopped),
        now=15
    )

    assert (
        results[0].classification
        == TerminationType.OOM_TERMINATION
    )

    assert results[0].failure is None


def test_missing_exit_code(detector):

    die = create_event(
        DockerEventAction.DIE, 5
    )

    running = create_state(started_at=6)

    detector.detect(
        create_result(running, [die]),
        now=6
    )

    results = detector.detect(
        create_result(running),
        now=16
    )

    assert (
        results[0].classification
        == TerminationType.UNKNOWN_TERMINATION
    )

    assert results[0].failure is None


def test_missing_termination_event(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    stopped = create_state(
        running=False,
        exit_code=1
    )

    detector.detect(
        create_result(stopped),
        now=5
    )

    results = detector.detect(
        create_result(stopped),
        now=15
    )

    assert (
        results[0].classification
        == TerminationType.UNKNOWN_TERMINATION
    )

    assert results[0].failure is None


def test_historical_event_is_ignored(detector):

    die = create_event(
        DockerEventAction.DIE, -10, 1
    )

    detector.detect(
        create_result(create_state(), [die]),
        now=0
    )

    assert detector.detect(
        create_result(create_state()),
        now=15
    ) == ()


def test_conflicting_exit_codes(detector):

    stopped = create_state(
        running=False,
        exit_code=2
    )

    die = create_event(
        DockerEventAction.DIE, 5, 1
    )

    detector.detect(
        create_result(stopped, [die]),
        now=5
    )

    results = detector.detect(
        create_result(stopped),
        now=15
    )

    assert (
        results[0].classification
        == TerminationType.UNKNOWN_TERMINATION
    )

    assert results[0].failure is None


def test_incomplete_event_evidence(detector):

    die = create_event(
        DockerEventAction.DIE, 5, 1
    )

    detector.detect(
        create_result(create_state(), [die]),
        now=5
    )

    detector.detect(
        create_result(
            create_state(),
            events_status=DockerStatus.UNREACHABLE
        ),
        now=10
    )

    results = detector.detect(
        create_result(create_state()),
        now=15
    )

    assert (
        results[0].classification
        == TerminationType.UNKNOWN_TERMINATION
    )

    assert results[0].failure is None


def test_multiple_terminations_are_separated(detector):

    events = [
        create_event(DockerEventAction.DIE, 5, 1),
        create_event(DockerEventAction.START, 6),
        create_event(DockerEventAction.KILL, 7),
        create_event(DockerEventAction.DIE, 8, 0),
        create_event(DockerEventAction.STOP, 9)
    ]

    stopped = create_state(
        running=False,
        started_at=6,
        finished_at=8
    )

    detector.detect(
        create_result(stopped, events),
        now=10
    )

    results = detector.detect(
        create_result(stopped),
        now=20
    )

    assert len(results) == 2

    assert (
        results[0].classification
        == TerminationType.SERVICE_CRASH
    )

    assert (
        results[1].classification
        == TerminationType.NORMAL_SHUTDOWN
    )

    assert results[1].failure is None