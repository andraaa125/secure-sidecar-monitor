import math

from alert_types import (
    FailureType,
    Severity,
    DetectionSource
)

from failure_detector import FailureEvent
from metrics_monitor import MetricsResult, MetricsStatus


class SilentStallDetector:

    def __init__(
        self,
        threshold_seconds: float = 30.0,
        max_sample_gap_seconds: float = 13.0
    ):

        if (
            not math.isfinite(threshold_seconds)
            or threshold_seconds <= 0
            or not math.isfinite(max_sample_gap_seconds)
            or max_sample_gap_seconds <= 0
        ):
            raise ValueError("Invalid stall detection configuration.")

        self.threshold_seconds = threshold_seconds
        self.max_sample_gap_seconds = max_sample_gap_seconds

        self.reset()

    def reset(self):

        self.previous_snapshot = None
        self.service_epoch = None
        self.stall_started_at = None
        self.alerted = False

    def detect(
        self,
        result: MetricsResult,
        healthy: bool,
        service_epoch: tuple[str, str, int] | None
    ) -> FailureEvent | None:

        if (
            not healthy
            or service_epoch is None
            or result.status != MetricsStatus.AVAILABLE
            or result.snapshot is None
        ):
            self.reset()
            return None

        snapshot = result.snapshot

        # Reset observations after a restart or recreation.
        if service_epoch != self.service_epoch:

            self.reset()
            self.service_epoch = service_epoch

        previous = self.previous_snapshot

        self.previous_snapshot = snapshot

        # Idle services cannot be classified as stalled.
        if snapshot.requests_running <= 0:

            self.stall_started_at = None
            self.alerted = False

            return None

        # Establish a fresh baseline.
        if (
            previous is None
            or previous.requests_running <= 0
            or result.counter_reset
            or not result.comparable
        ):

            self.stall_started_at = snapshot.sampled_at
            self.alerted = False

            return None

        sample_gap = (
            snapshot.sampled_at - previous.sampled_at
        )

        # Do not assume continuous observations across long gaps.
        if (
            sample_gap <= 0
            or sample_gap > self.max_sample_gap_seconds
        ):

            self.stall_started_at = snapshot.sampled_at
            self.alerted = False

            return None

        # Detect counter discontinuities defensively.
        if (
            snapshot.generation_tokens_total
            < previous.generation_tokens_total
            or snapshot.request_success_total
            < previous.request_success_total
        ):

            self.stall_started_at = snapshot.sampled_at
            self.alerted = False

            return None

        # Any generation or completion progress clears the stall.
        progress_detected = (
            snapshot.generation_tokens_total
            > previous.generation_tokens_total
            or snapshot.request_success_total
            > previous.request_success_total
        )

        if progress_detected:

            self.stall_started_at = snapshot.sampled_at
            self.alerted = False

            return None

        if self.stall_started_at is None:

            self.stall_started_at = snapshot.sampled_at

            return None

        elapsed = (
            snapshot.sampled_at - self.stall_started_at
        )

        # Produce one alert per continuously observed stall.
        if (
            elapsed >= self.threshold_seconds
            and not self.alerted
        ):

            self.alerted = True

            return FailureEvent(
                failure_type=FailureType.SILENT_STALL,
                severity=Severity.CRITICAL,
                detection_source=DetectionSource.METRICS
            )

        return None