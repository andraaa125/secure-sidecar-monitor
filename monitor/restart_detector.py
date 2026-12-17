import time

from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from alert_types import (
    FailureType,
    Severity,
    DetectionSource
)

from docker_models import (
    DockerEventAction,
    DockerStatus,
    LifecycleResult
)

from failure_detector import FailureEvent


class LifecycleChange(str, Enum):
    RESTART = "RESTART"
    RECREATION = "RECREATION"


@dataclass(frozen=True)
class RestartResult:
    classification: LifecycleChange
    failure: FailureEvent


@dataclass
class RunObservation:
    container_id: str
    observed_at: float
    is_restart: bool

    start_event_ns: int | None = None
    restart_event_ns: int | None = None
    inspect_start_ns: int | None = None

    emitted: bool = False


class RestartDetector:

    MAX_HISTORY = 4096
    MATCH_TOLERANCE_NS = 1_000_000_000

    def __init__(
        self,
        settlement_seconds: float = 10.0,
        started_at_ns: int | None = None
    ):

        self.settlement_seconds = settlement_seconds

        self.started_at_ns = (
            time.time_ns()
            if started_at_ns is None
            else started_at_ns
        )

        self.current_id: str | None = None
        self.has_started = False

        self.seen_events = OrderedDict()
        self.retired_ids = OrderedDict()

        self.runs = deque(maxlen=self.MAX_HISTORY)

    @staticmethod
    def parse_timestamp(value: str) -> int | None:

        try:
            parsed = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

            if parsed.tzinfo is None:
                return None

            result = int(
                parsed.timestamp() * 1_000_000_000
            )

            return result if result > 0 else None

        except (ValueError, OverflowError, OSError):
            return None

    def create_result(
        self,
        classification: LifecycleChange,
        source: DetectionSource
    ) -> RestartResult:

        return RestartResult(
            classification=classification,
            failure=FailureEvent(
                failure_type=FailureType.CONTAINER_RESTART,
                severity=Severity.WARNING,
                detection_source=source
            )
        )

    def observe_identity(
        self,
        container_id: str,
        source: DetectionSource
    ) -> RestartResult | None:

        if container_id in self.retired_ids:
            return None

        if self.current_id is None:

            self.current_id = container_id
            return None

        if self.current_id == container_id:
            return None

        self.retired_ids[self.current_id] = None

        if len(self.retired_ids) > self.MAX_HISTORY:
            self.retired_ids.popitem(last=False)

        self.current_id = container_id
        self.has_started = False

        return self.create_result(
            LifecycleChange.RECREATION,
            source
        )

    def find_matching_run(
        self,
        container_id: str,
        timestamp_ns: int,
        field: str
    ) -> RunObservation | None:

        candidates = []

        for run in self.runs:

            if run.container_id != container_id:
                continue

            if getattr(run, field) is not None:
                continue

            anchors = [
                value
                for value in (
                    run.start_event_ns,
                    run.restart_event_ns,
                    run.inspect_start_ns
                )
                if value is not None
            ]

            if not anchors:
                continue

            distance = min(
                abs(timestamp_ns - value)
                for value in anchors
            )

            if distance <= self.MATCH_TOLERANCE_NS:

                candidates.append(
                    (distance, run)
                )

        if not candidates:
            return None

        return min(
            candidates,
            key=lambda item: item[0]
        )[1]

    def observe_run(
        self,
        container_id: str,
        timestamp_ns: int,
        field: str,
        now: float
    ):

        # Repeated observations of the same start are ignored.
        for run in self.runs:

            if (
                run.container_id == container_id
                and getattr(run, field) == timestamp_ns
            ):
                return

        matching = self.find_matching_run(
            container_id,
            timestamp_ns,
            field
        )

        explicit_restart = (
            field == "restart_event_ns"
        )

        if matching is not None:

            setattr(
                matching,
                field,
                timestamp_ns
            )

            if explicit_restart:
                matching.is_restart = True

            self.has_started = True

            return

        # Historical state establishes a baseline only.
        historical_state = (
            field == "inspect_start_ns"
            and timestamp_ns < self.started_at_ns
        )

        if (
            field == "inspect_start_ns"
            and self.has_started
            and not historical_state
        ):

            latest_event = max(
                (
                    run.start_event_ns
                    for run in self.runs
                    if (
                        run.container_id == container_id
                        and run.start_event_ns is not None
                    )
                ),
                default=0
            )

            # Ignore a state snapshot preceding a newer event.
            if timestamp_ns < latest_event:
                return

        run = RunObservation(
            container_id=container_id,
            observed_at=now,
            is_restart=(
                not historical_state
                and (
                    self.has_started
                    or explicit_restart
                )
            )
        )

        setattr(
            run,
            field,
            timestamp_ns
        )

        self.runs.append(run)

        self.has_started = True

    def detect(
        self,
        result: LifecycleResult,
        now: float | None = None
    ) -> tuple[RestartResult, ...]:

        if now is None:
            now = time.monotonic()

        outcomes = []

        if result.events_status == DockerStatus.AVAILABLE:

            for event in sorted(
                result.events,
                key=lambda item: item.timestamp_nano
            ):

                key = (
                    event.container_id,
                    event.action,
                    event.timestamp_nano
                )

                if key in self.seen_events:
                    continue

                self.seen_events[key] = None

                if len(self.seen_events) > self.MAX_HISTORY:
                    self.seen_events.popitem(last=False)

                if event.timestamp_nano < self.started_at_ns:
                    continue

                if event.container_id in self.retired_ids:
                    continue

                if event.action in {
                    DockerEventAction.DIE,
                    DockerEventAction.STOP
                }:

                    if self.current_id is None:
                        self.current_id = event.container_id

                    if self.current_id == event.container_id:
                        self.has_started = True

                    continue

                if event.action not in {
                    DockerEventAction.START,
                    DockerEventAction.RESTART
                }:
                    continue

                recreation = self.observe_identity(
                    event.container_id,
                    DetectionSource.DOCKER_EVENT
                )

                if recreation is not None:
                    outcomes.append(recreation)

                field = (
                    "start_event_ns"
                    if event.action == DockerEventAction.START
                    else "restart_event_ns"
                )

                self.observe_run(
                    event.container_id,
                    event.timestamp_nano,
                    field,
                    now
                )

        if (
            result.state_status == DockerStatus.AVAILABLE
            and result.state is not None
        ):

            state = result.state

            if state.container_id not in self.retired_ids:

                recreation = self.observe_identity(
                    state.container_id,
                    DetectionSource.DOCKER_INSPECT
                )

                if recreation is not None:
                    outcomes.append(recreation)

                started_at = self.parse_timestamp(
                    state.started_at
                )

                if started_at is not None:

                    self.observe_run(
                        state.container_id,
                        started_at,
                        "inspect_start_ns",
                        now
                    )

        for run in self.runs:

            if not run.is_restart or run.emitted:
                continue

            has_event_evidence = (
                run.start_event_ns is not None
                or run.restart_event_ns is not None
            )

            # Allow delayed Docker events to match Inspect evidence.
            if (
                not has_event_evidence
                and now - run.observed_at < self.settlement_seconds
            ):
                continue

            source = (
                DetectionSource.DOCKER_EVENT
                if has_event_evidence
                else DetectionSource.DOCKER_INSPECT
            )

            outcomes.append(
                self.create_result(
                    LifecycleChange.RESTART,
                    source
                )
            )

            run.emitted = True

        return tuple(outcomes)