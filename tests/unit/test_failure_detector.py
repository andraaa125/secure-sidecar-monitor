import pytest

from health_monitor import HealthCheckResult, HealthStatus
from failure_detector import FailureDetector
from alert_types import FailureType, Severity, DetectionSource


def test_healthy_service_produces_no_failure():

    detector = FailureDetector()

    result = HealthCheckResult(
        status=HealthStatus.HEALTHY,
        status_code=200
    )

    assert detector.detect(result) is None


@pytest.mark.parametrize(
    "health_status, failure_type, severity",
    [
        (
            HealthStatus.UNHEALTHY,
            FailureType.SERVICE_UNAVAILABLE,
            Severity.WARNING
        ),
        (
            HealthStatus.TIMEOUT,
            FailureType.SERVICE_UNRESPONSIVE,
            Severity.WARNING
        ),
        (
            HealthStatus.UNREACHABLE,
            FailureType.SERVICE_UNREACHABLE,
            Severity.CRITICAL
        ),
    ]
)
def test_failure_classification(
    health_status,
    failure_type,
    severity
):

    detector = FailureDetector()

    result = HealthCheckResult(status=health_status)

    event = detector.detect(result)

    assert event is not None
    assert event.failure_type == failure_type
    assert event.severity == severity

    assert (
        event.detection_source
        == DetectionSource.HTTP_HEALTH_CHECK
    )


def test_duplicate_failure_is_suppressed():

    detector = FailureDetector()

    result = HealthCheckResult(
        status=HealthStatus.UNHEALTHY,
        status_code=503
    )

    assert detector.detect(result) is not None
    assert detector.detect(result) is None
    assert detector.detect(result) is None


def test_failure_type_change_generates_new_event():

    detector = FailureDetector()

    unavailable = HealthCheckResult(
        status=HealthStatus.UNHEALTHY,
        status_code=503
    )

    timeout = HealthCheckResult(
        status=HealthStatus.TIMEOUT
    )

    first_event = detector.detect(unavailable)
    second_event = detector.detect(timeout)

    assert first_event is not None
    assert second_event is not None

    assert (
        first_event.failure_type
        != second_event.failure_type
    )


def test_failure_can_reoccur_after_recovery():

    detector = FailureDetector()

    failure = HealthCheckResult(
        status=HealthStatus.UNHEALTHY,
        status_code=503
    )

    healthy = HealthCheckResult(
        status=HealthStatus.HEALTHY,
        status_code=200
    )

    assert detector.detect(failure) is not None
    assert detector.detect(healthy) is None
    assert detector.active_failure is None
    assert detector.detect(failure) is not None


def test_unreachable_is_not_classified_as_crash():

    detector = FailureDetector()

    result = HealthCheckResult(
        status=HealthStatus.UNREACHABLE
    )

    event = detector.detect(result)

    assert event is not None
    assert event.failure_type == FailureType.SERVICE_UNREACHABLE
    assert event.failure_type != FailureType.SERVICE_CRASH
    assert event.failure_type != FailureType.HOST_OOM