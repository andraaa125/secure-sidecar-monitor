import logging
import math
import time

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock

from alert_types import FailureType
from failure_detector import FailureEvent
from health_monitor import HealthStatus


logger = logging.getLogger("sidecar-monitor")


ContainerScope = tuple[str, int]


@dataclass(frozen=True)
class PendingHealthIncident:

    failure: FailureEvent
    scope: ContainerScope
    observed_at: float
    timestamp_ns: int


@dataclass(frozen=True)
class CauseEvidence:

    failure_type: FailureType
    scope: ContainerScope
    observed_at: float
    timestamp_ns: int


class FailureCorrelator:

    MAX_RECENT_CAUSES = 64

    SPECIFIC_CAUSES = frozenset({
        FailureType.SERVICE_CRASH,
        FailureType.CONTAINER_OOM
    })

    def __init__(
        self,
        wait_seconds: float = 20.0,
        evidence_window_seconds: float = 8.0
    ):

        if (
            not math.isfinite(wait_seconds)
            or wait_seconds <= 0
            or not math.isfinite(evidence_window_seconds)
            or evidence_window_seconds <= 0
        ):
            raise ValueError(
                "Invalid correlation configuration."
            )

        self.wait_seconds = wait_seconds

        self.evidence_window_ns = int(
            evidence_window_seconds * 1_000_000_000
        )

        self.active_health_failure = None
        self.pending_health = None

        self.recent_causes = OrderedDict()

        self.lock = Lock()

    def prune(self, now):

        expired = [
            key
            for key, evidence in self.recent_causes.items()
            if now - evidence.observed_at > self.wait_seconds
        ]

        for key in expired:
            del self.recent_causes[key]

    def matches(self, pending, evidence):

        return (
            pending.scope == evidence.scope
            and abs(
                pending.timestamp_ns - evidence.timestamp_ns
            ) <= self.evidence_window_ns
        )

    def flush_pending(self):

        if self.pending_health is None:
            return ()

        failure = self.pending_health.failure

        self.pending_health = None

        return (failure,)

    def flush_expired(self, now):

        if (
            self.pending_health is not None
            and now - self.pending_health.observed_at
            >= self.wait_seconds
        ):

            return self.flush_pending()

        return ()

    def log_correlation(self, failure_type):

        logger.info(
            "Correlated SERVICE_UNREACHABLE with %s.",
            failure_type.value
        )

    def process_health(
        self,
        status: HealthStatus,
        failure: FailureEvent | None,
        scope: ContainerScope | None,
        now: float | None = None,
        timestamp_ns: int | None = None
    ) -> tuple[FailureEvent, ...]:

        if now is None:
            now = time.monotonic()

        if timestamp_ns is None:
            timestamp_ns = time.time_ns()

        with self.lock:

            self.prune(now)

            if status == HealthStatus.HEALTHY:

                outcomes = self.flush_pending()

                if self.active_health_failure is not None:

                    self.recent_causes.clear()

                self.active_health_failure = None

                return outcomes

            if (
                failure is None
                or failure.failure_type
                == self.active_health_failure
            ):

                return self.flush_expired(now)

            # Preserve a previous unresolved health failure.
            outcomes = list(self.flush_pending())

            self.active_health_failure = (
                failure.failure_type
            )

            # Delay only an ambiguous connection failure.
            if (
                failure.failure_type
                != FailureType.SERVICE_UNREACHABLE
                or scope is None
            ):

                outcomes.append(failure)

                return tuple(outcomes)

            pending = PendingHealthIncident(
                failure=failure,
                scope=scope,
                observed_at=now,
                timestamp_ns=timestamp_ns
            )

            # A specific cause may have arrived first.
            for evidence in self.recent_causes.values():

                if self.matches(pending, evidence):

                    self.log_correlation(
                        evidence.failure_type
                    )

                    return tuple(outcomes)

            self.pending_health = pending

            logger.info(
                "Health incident awaiting correlation."
            )

            return tuple(outcomes)

    def process_specific(
        self,
        failure: FailureEvent,
        now: float | None = None
    ) -> tuple[FailureEvent, ...]:

        if now is None:
            now = time.monotonic()

        with self.lock:

            self.prune(now)

            scope = failure.correlation_scope

            timestamp_ns = (
                failure.correlation_timestamp_ns
            )

            # Independent failures remain independent.
            if (
                failure.failure_type
                not in self.SPECIFIC_CAUSES
                or scope is None
                or timestamp_ns is None
            ):

                return (
                    *self.flush_expired(now),
                    failure
                )

            key = (
                scope,
                failure.failure_type
            )

            # One confirmed termination of each type per run.
            if key in self.recent_causes:

                return self.flush_expired(now)

            evidence = CauseEvidence(
                failure_type=failure.failure_type,
                scope=scope,
                observed_at=now,
                timestamp_ns=timestamp_ns
            )

            self.recent_causes[key] = evidence

            while (
                len(self.recent_causes)
                > self.MAX_RECENT_CAUSES
            ):

                self.recent_causes.popitem(last=False)

            pending = self.pending_health

            if (
                pending is not None
                and now - pending.observed_at
                <= self.wait_seconds
                and self.matches(pending, evidence)
            ):

                self.pending_health = None

                self.log_correlation(
                    failure.failure_type
                )

            return (
                *self.flush_expired(now),
                failure
            )