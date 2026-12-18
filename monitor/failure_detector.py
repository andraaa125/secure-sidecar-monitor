from dataclasses import dataclass, field

from health_monitor import HealthCheckResult, HealthStatus

from alert_types import (
    FailureType,
    Severity,
    DetectionSource,
)


@dataclass(frozen=True)
class FailureEvent:

    failure_type: FailureType
    severity: Severity
    detection_source: DetectionSource

    correlation_scope: tuple[str, int] | None = field(
        default=None,
        compare=False,
        repr=False
    )

    correlation_timestamp_ns: int | None = field(
        default=None,
        compare=False,
        repr=False
    )


class FailureDetector:

    def __init__(self):
        self.active_failure: FailureType | None = None

    def detect(
        self,
        result: HealthCheckResult
    ) -> FailureEvent | None:

        if result.status == HealthStatus.HEALTHY:
            self.active_failure = None
            return None

        classification = {
            HealthStatus.UNHEALTHY: (
                FailureType.SERVICE_UNAVAILABLE,
                Severity.WARNING
            ),
            HealthStatus.TIMEOUT: (
                FailureType.SERVICE_UNRESPONSIVE,
                Severity.WARNING
            ),
            HealthStatus.UNREACHABLE: (
                FailureType.SERVICE_UNREACHABLE,
                Severity.CRITICAL
            )
        }

        failure_type, severity = classification[result.status]

        # Avoid duplicate events for the same active failure.
        if self.active_failure == failure_type:
            return None

        self.active_failure = failure_type

        return FailureEvent(
            failure_type=failure_type,
            severity=severity,
            detection_source=DetectionSource.HTTP_HEALTH_CHECK
        )