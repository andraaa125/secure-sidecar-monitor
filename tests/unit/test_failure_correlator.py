import json

import pytest

from alert_model import Alert

from alert_types import (
    FailureType,
    Severity,
    DetectionSource
)

from failure_detector import FailureEvent
from failure_correlator import FailureCorrelator
from health_monitor import HealthStatus


BASE_NS = 1800000000000000000
SECOND = 1_000_000_000

SCOPE = ("a" * 64, BASE_NS - 100 * SECOND)

OTHER_SCOPE = ("b" * 64, BASE_NS - 100 * SECOND)

NEW_RUN_SCOPE = (
    "a" * 64,
    BASE_NS - 50 * SECOND
)


@pytest.fixture
def correlator():

    return FailureCorrelator(
        wait_seconds=20,
        evidence_window_seconds=8
    )


def unreachable():

    return FailureEvent(
        failure_type=FailureType.SERVICE_UNREACHABLE,
        severity=Severity.CRITICAL,
        detection_source=DetectionSource.HTTP_HEALTH_CHECK
    )


def specific(
    failure_type=FailureType.SERVICE_CRASH,
    scope=SCOPE,
    offset=0,
    source=DetectionSource.DOCKER_INSPECT
):

    return FailureEvent(
        failure_type=failure_type,
        severity=Severity.CRITICAL,
        detection_source=source,
        correlation_scope=scope,
        correlation_timestamp_ns=BASE_NS + offset * SECOND
    )


def begin_health_incident(correlator, scope=SCOPE):

    return correlator.process_health(
        status=HealthStatus.UNREACHABLE,
        failure=unreachable(),
        scope=scope,
        now=0,
        timestamp_ns=BASE_NS
    )


def poll_health(correlator, now):

    return correlator.process_health(
        status=HealthStatus.UNREACHABLE,
        failure=None,
        scope=SCOPE,
        now=now,
        timestamp_ns=BASE_NS + now * SECOND
    )


def recover(correlator, now):

    return correlator.process_health(
        status=HealthStatus.HEALTHY,
        failure=None,
        scope=SCOPE,
        now=now,
        timestamp_ns=BASE_NS + now * SECOND
    )


@pytest.mark.parametrize(
    "failure_type",
    [
        FailureType.SERVICE_CRASH,
        FailureType.CONTAINER_OOM
    ]
)
def test_specific_cause_replaces_generic_alert(
    correlator,
    failure_type
):

    assert begin_health_incident(correlator) == ()

    failure = specific(failure_type)

    outcomes = correlator.process_specific(
        failure,
        now=10
    )

    assert outcomes == (failure,)
    assert correlator.pending_health is None

    assert poll_health(correlator, 25) == ()


def test_specific_cause_arrives_before_health_failure(
    correlator
):

    failure = specific()

    assert correlator.process_specific(
        failure,
        now=0
    ) == (failure,)

    assert correlator.process_health(
        status=HealthStatus.UNREACHABLE,
        failure=unreachable(),
        scope=SCOPE,
        now=5,
        timestamp_ns=BASE_NS + 5 * SECOND
    ) == ()

    assert correlator.pending_health is None


def test_unexplained_health_failure_is_preserved(
    correlator
):

    assert begin_health_incident(correlator) == ()

    assert poll_health(correlator, 10) == ()

    outcomes = poll_health(correlator, 20)

    assert len(outcomes) == 1

    assert outcomes[0].failure_type == (
        FailureType.SERVICE_UNREACHABLE
    )

    assert poll_health(correlator, 30) == ()


def test_missing_container_scope_does_not_suppress_health(
    correlator
):

    outcomes = begin_health_incident(
        correlator,
        scope=None
    )

    assert outcomes == (unreachable(),)


@pytest.mark.parametrize(
    "scope",
    [
        OTHER_SCOPE,
        NEW_RUN_SCOPE,
        None
    ]
)
def test_unrelated_container_lifecycle_is_not_correlated(
    correlator,
    scope
):

    begin_health_incident(correlator)

    failure = specific(scope=scope)

    assert correlator.process_specific(
        failure,
        now=10
    ) == (failure,)

    assert correlator.pending_health is not None

    assert poll_health(
        correlator,
        20
    ) == (unreachable(),)


def test_temporally_unrelated_event_is_not_correlated(
    correlator
):

    begin_health_incident(correlator)

    failure = specific(offset=15)

    assert correlator.process_specific(
        failure,
        now=15
    ) == (failure,)

    assert poll_health(
        correlator,
        20
    ) == (unreachable(),)


def test_late_specific_failure_is_not_lost(correlator):

    begin_health_incident(correlator)

    assert poll_health(
        correlator,
        20
    ) == (unreachable(),)

    failure = specific()

    assert correlator.process_specific(
        failure,
        now=25
    ) == (failure,)


def test_missing_specific_timestamp_is_not_correlated(
    correlator
):

    begin_health_incident(correlator)

    failure = FailureEvent(
        failure_type=FailureType.SERVICE_CRASH,
        severity=Severity.CRITICAL,
        detection_source=DetectionSource.DOCKER_EVENT,
        correlation_scope=SCOPE
    )

    assert correlator.process_specific(
        failure,
        now=10
    ) == (failure,)

    assert poll_health(
        correlator,
        20
    ) == (unreachable(),)


@pytest.mark.parametrize(
    "failure_type,source",
    [
        (
            FailureType.GPU_OOM,
            DetectionSource.APPLICATION_LOG
        ),
        (
            FailureType.CUDA_ERROR,
            DetectionSource.APPLICATION_LOG
        ),
        (
            FailureType.HOST_OOM,
            DetectionSource.SIMULATED_HOST_EVENT
        ),
        (
            FailureType.CONTAINER_RESTART,
            DetectionSource.DOCKER_EVENT
        ),
        (
            FailureType.SILENT_STALL,
            DetectionSource.METRICS
        )
    ]
)
def test_independent_failures_are_preserved(
    correlator,
    failure_type,
    source
):

    begin_health_incident(correlator)

    failure = specific(
        failure_type=failure_type,
        source=source
    )

    assert correlator.process_specific(
        failure,
        now=10
    ) == (failure,)

    assert poll_health(
        correlator,
        20
    ) == (unreachable(),)


@pytest.mark.parametrize(
    "status,failure_type",
    [
        (
            HealthStatus.UNHEALTHY,
            FailureType.SERVICE_UNAVAILABLE
        ),
        (
            HealthStatus.TIMEOUT,
            FailureType.SERVICE_UNRESPONSIVE
        )
    ]
)
def test_other_health_failures_are_not_delayed(
    correlator,
    status,
    failure_type
):

    failure = FailureEvent(
        failure_type=failure_type,
        severity=Severity.WARNING,
        detection_source=DetectionSource.HTTP_HEALTH_CHECK
    )

    assert correlator.process_health(
        status=status,
        failure=failure,
        scope=SCOPE,
        now=0,
        timestamp_ns=BASE_NS
    ) == (failure,)


def test_duplicate_specific_observations_are_ignored(
    correlator
):

    failure = specific()

    assert correlator.process_specific(
        failure,
        now=0
    ) == (failure,)

    assert correlator.process_specific(
        failure,
        now=5
    ) == ()


def test_duplicate_health_observations_are_ignored(
    correlator
):

    begin_health_incident(correlator)

    assert correlator.process_health(
        status=HealthStatus.UNREACHABLE,
        failure=unreachable(),
        scope=SCOPE,
        now=5,
        timestamp_ns=BASE_NS + 5 * SECOND
    ) == ()

    assert poll_health(
        correlator,
        20
    ) == (unreachable(),)

    assert poll_health(correlator, 25) == ()


def test_recovery_preserves_unresolved_health_failure(
    correlator
):

    begin_health_incident(correlator)

    assert recover(
        correlator,
        10
    ) == (unreachable(),)

    assert correlator.pending_health is None

    assert correlator.active_health_failure is None


def test_recovery_clears_correlated_incident(correlator):

    begin_health_incident(correlator)

    correlator.process_specific(
        specific(),
        now=10
    )

    assert recover(correlator, 15) == ()

    assert correlator.active_health_failure is None
    assert correlator.pending_health is None
    assert len(correlator.recent_causes) == 0


def test_new_failure_can_occur_after_recovery(correlator):

    begin_health_incident(correlator)

    correlator.process_specific(
        specific(),
        now=10
    )

    recover(correlator, 15)

    assert correlator.process_health(
        status=HealthStatus.UNREACHABLE,
        failure=unreachable(),
        scope=NEW_RUN_SCOPE,
        now=30,
        timestamp_ns=BASE_NS + 30 * SECOND
    ) == ()

    assert correlator.process_health(
        status=HealthStatus.UNREACHABLE,
        failure=None,
        scope=NEW_RUN_SCOPE,
        now=50,
        timestamp_ns=BASE_NS + 50 * SECOND
    ) == (unreachable(),)


def test_recent_cause_history_is_bounded(correlator):

    correlator.MAX_RECENT_CAUSES = 3

    for index in range(10):

        scope = (
            f"{index:064x}",
            BASE_NS - SECOND
        )

        correlator.process_specific(
            specific(scope=scope),
            now=0
        )

    assert len(correlator.recent_causes) == 3


def test_expired_evidence_is_removed(correlator):

    correlator.process_specific(
        specific(),
        now=0
    )

    assert len(correlator.recent_causes) == 1

    recover(correlator, 25)

    assert len(correlator.recent_causes) == 0


def test_internal_correlation_data_is_not_in_alert(
    correlator
):

    failure = specific()

    outcomes = correlator.process_specific(
        failure,
        now=0
    )

    alert = Alert.from_failure(
        service_id="mock-vllm",
        failure=outcomes[0]
    )

    payload = json.loads(alert.to_json())

    assert set(payload) == {
        "schema_version",
        "alert_id",
        "timestamp",
        "service_id",
        "failure_type",
        "severity",
        "detection_source"
    }

    assert "correlation_scope" not in payload
    assert "correlation_timestamp_ns" not in payload

    assert payload["failure_type"] == "SERVICE_CRASH"