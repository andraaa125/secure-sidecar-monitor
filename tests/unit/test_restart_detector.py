from datetime import datetime, timezone

import pytest

from restart_detector import (
    RestartDetector,
    LifecycleChange
)

from alert_types import (
    FailureType,
    Severity,
    DetectionSource
)

from docker_models import (
    ContainerState,
    ContainerStatus,
    DockerEvent,
    DockerEventAction,
    DockerStatus,
    LifecycleResult
)


CONTAINER_ID = "a" * 64
NEW_CONTAINER_ID = "b" * 64

BASE_TIME = 1800000000


def create_state(
    container_id=CONTAINER_ID,
    started_at=-10,
    running=True,
    restart_count=0
):

    return ContainerState(
        container_id=container_id,
        container_name="mock-vllm",
        status=(
            ContainerStatus.RUNNING
            if running
            else ContainerStatus.EXITED
        ),
        running=running,
        restarting=False,
        oom_killed=False,
        exit_code=0,
        started_at=datetime.fromtimestamp(
            BASE_TIME + started_at,
            tz=timezone.utc
        ).isoformat(),
        finished_at="0001-01-01T00:00:00Z",
        restart_count=restart_count
    )


def create_event(
    action,
    offset,
    container_id=CONTAINER_ID
):

    return DockerEvent(
        container_id=container_id,
        action=action,
        timestamp=BASE_TIME + offset,
        timestamp_nano=(
            BASE_TIME + offset
        ) * 1_000_000_000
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

    return RestartDetector(
        settlement_seconds=10,
        started_at_ns=BASE_TIME * 1_000_000_000
    )


def test_existing_container_is_not_restart(detector):

    result = create_result(create_state())

    assert detector.detect(result, now=0) == ()
    assert detector.detect(result, now=15) == ()


def test_initial_container_startup(detector):

    result = create_result(
        create_state(started_at=5),
        [
            create_event(DockerEventAction.CREATE, 4),
            create_event(DockerEventAction.START, 5)
        ]
    )

    assert detector.detect(result, now=5) == ()
    assert detector.detect(result, now=15) == ()


def test_container_restart_detected(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    result = create_result(
        create_state(started_at=6),
        [
            create_event(DockerEventAction.STOP, 4),
            create_event(DockerEventAction.DIE, 5),
            create_event(DockerEventAction.START, 6),
            create_event(DockerEventAction.RESTART, 7)
        ]
    )

    results = detector.detect(result, now=7)

    assert len(results) == 1

    assert (
        results[0].classification
        == LifecycleChange.RESTART
    )

    assert (
        results[0].failure.failure_type
        == FailureType.CONTAINER_RESTART
    )

    assert (
        results[0].failure.severity
        == Severity.WARNING
    )

    assert (
        results[0].failure.detection_source
        == DetectionSource.DOCKER_EVENT
    )


def test_duplicate_restart_events(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    result = create_result(
        create_state(started_at=5),
        [
            create_event(DockerEventAction.START, 5),
            create_event(DockerEventAction.RESTART, 6)
        ]
    )

    assert len(
        detector.detect(result, now=6)
    ) == 1

    assert detector.detect(result, now=15) == ()

    assert detector.detect(result, now=25) == ()


def test_restart_event_arriving_later(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    state = create_state(started_at=5)

    results = detector.detect(
        create_result(
            state,
            [create_event(DockerEventAction.START, 5)]
        ),
        now=5
    )

    assert len(results) == 1

    results = detector.detect(
        create_result(
            state,
            [create_event(DockerEventAction.RESTART, 6)]
        ),
        now=10
    )

    assert results == ()


def test_container_recreation_using_events(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    result = create_result(
        create_state(
            container_id=NEW_CONTAINER_ID,
            started_at=6
        ),
        [
            create_event(DockerEventAction.STOP, 4),
            create_event(DockerEventAction.DESTROY, 5),
            create_event(
                DockerEventAction.START,
                6,
                NEW_CONTAINER_ID
            )
        ]
    )

    results = detector.detect(result, now=6)

    assert len(results) == 1

    assert (
        results[0].classification
        == LifecycleChange.RECREATION
    )

    assert detector.detect(result, now=20) == ()


def test_container_recreation_using_inspect(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    result = create_result(
        create_state(
            container_id=NEW_CONTAINER_ID,
            started_at=5
        )
    )

    results = detector.detect(result, now=5)

    assert len(results) == 1

    assert (
        results[0].classification
        == LifecycleChange.RECREATION
    )

    assert (
        results[0].failure.detection_source
        == DetectionSource.DOCKER_INSPECT
    )

    assert detector.detect(result, now=20) == ()


def test_restart_using_inspect(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    result = create_result(
        create_state(
            started_at=5,
            restart_count=1
        ),
        events_status=DockerStatus.UNREACHABLE
    )

    assert detector.detect(result, now=5) == ()

    results = detector.detect(result, now=15)

    assert len(results) == 1

    assert (
        results[0].classification
        == LifecycleChange.RESTART
    )

    assert (
        results[0].failure.detection_source
        == DetectionSource.DOCKER_INSPECT
    )


def test_event_after_inspect_does_not_duplicate_alert(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    state = create_state(started_at=5)

    detector.detect(
        create_result(state),
        now=5
    )

    assert len(
        detector.detect(
            create_result(state),
            now=15
        )
    ) == 1

    events = [
        create_event(DockerEventAction.START, 5),
        create_event(DockerEventAction.RESTART, 6)
    ]

    assert detector.detect(
        create_result(state, events),
        now=20
    ) == ()


def test_historical_events_are_ignored(detector):

    result = create_result(
        create_state(),
        [
            create_event(DockerEventAction.START, -10),
            create_event(DockerEventAction.RESTART, -9)
        ]
    )

    assert detector.detect(result, now=0) == ()
    assert detector.detect(result, now=15) == ()


def test_temporary_api_failure_is_not_restart(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    detector.detect(
        create_result(
            events_status=DockerStatus.UNREACHABLE
        ),
        now=5
    )

    assert detector.detect(
        create_result(create_state()),
        now=15
    ) == ()


def test_multiple_restarts_between_polls(detector):

    detector.detect(
        create_result(create_state()),
        now=0
    )

    events = [
        create_event(DockerEventAction.DIE, 3),
        create_event(DockerEventAction.START, 4),
        create_event(DockerEventAction.DIE, 6),
        create_event(DockerEventAction.START, 7)
    ]

    results = detector.detect(
        create_result(
            create_state(started_at=7),
            events
        ),
        now=10
    )

    assert len(results) == 2

    assert all(
        item.classification == LifecycleChange.RESTART
        for item in results
    )