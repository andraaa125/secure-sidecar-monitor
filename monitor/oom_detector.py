import re
import time

from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime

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

from failure_detector import FailureEvent


@dataclass
class OOMIncident:

    container_id: str
    observed_at: float

    event_ns: int | None = None

    state_started_ns: int | None = None
    state_finished_ns: int | None = None

    emitted: bool = False


class OOMDetector:

    MAX_HISTORY = 4096

    MATCH_TOLERANCE_NS = 5_000_000_000

    HOST_OOM_PATTERN = re.compile(
        r"ERROR:\s+SIMULATED HOST OOM: System memory exhausted"
    )

    def __init__(
        self,
        settlement_seconds: float = 10.0,
        enable_simulated_host_oom: bool = False,
        started_at_ns: int | None = None
    ):

        self.settlement_seconds = settlement_seconds

        self.enable_simulated_host_oom = (
            enable_simulated_host_oom
        )

        self.started_at_ns = (
            time.time_ns()
            if started_at_ns is None
            else started_at_ns
        )

        self.incidents = deque(
            maxlen=self.MAX_HISTORY
        )

        self.seen_host_signals = OrderedDict()

    @staticmethod
    def parse_timestamp(value: str) -> int | None:

        try:
            parsed = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

            if parsed.tzinfo is None:
                return None

            return int(
                parsed.timestamp() * 1_000_000_000
            )

        except (ValueError, OverflowError, OSError):
            return None

    def matches_state(
        self,
        event_ns: int,
        started_ns: int,
        finished_ns: int
    ) -> bool:

        return (
            event_ns >= started_ns
            and abs(event_ns - finished_ns)
            <= self.MATCH_TOLERANCE_NS
        )

    def register_oom_event(
        self,
        event: DockerEvent,
        now: float
    ):

        if event.action != DockerEventAction.OOM:
            return

        if event.timestamp_nano < self.started_at_ns:
            return

        for incident in self.incidents:

            if (
                incident.container_id == event.container_id
                and incident.event_ns == event.timestamp_nano
            ):
                return

        matching = [
            incident
            for incident in self.incidents
            if (
                incident.container_id == event.container_id
                and incident.event_ns is None
                and incident.state_started_ns is not None
                and incident.state_finished_ns is not None
                and self.matches_state(
                    event.timestamp_nano,
                    incident.state_started_ns,
                    incident.state_finished_ns
                )
            )
        ]

        if matching:

            incident = min(
                matching,
                key=lambda item: abs(
                    event.timestamp_nano
                    - item.state_finished_ns
                )
            )

            incident.event_ns = event.timestamp_nano

            return

        self.incidents.append(
            OOMIncident(
                container_id=event.container_id,
                observed_at=now,
                event_ns=event.timestamp_nano
            )
        )

    def register_oom_state(
        self,
        state: ContainerState,
        now: float
    ):

        # Exit code 137 alone is not OOM evidence.
        if not state.oom_killed:
            return

        if state.running:
            return

        if state.status not in {
            ContainerStatus.EXITED,
            ContainerStatus.DEAD
        }:
            return

        started_ns = self.parse_timestamp(
            state.started_at
        )

        finished_ns = self.parse_timestamp(
            state.finished_at
        )

        if started_ns is None or finished_ns is None:
            return

        if finished_ns < started_ns:
            return

        if finished_ns < self.started_at_ns:
            return

        for incident in self.incidents:

            if (
                incident.container_id == state.container_id
                and incident.state_started_ns == started_ns
                and incident.state_finished_ns == finished_ns
            ):
                return

        matching = [
            incident
            for incident in self.incidents
            if (
                incident.container_id == state.container_id
                and incident.event_ns is not None
                and incident.state_finished_ns is None
                and self.matches_state(
                    incident.event_ns,
                    started_ns,
                    finished_ns
                )
            )
        ]

        if matching:

            incident = min(
                matching,
                key=lambda item: abs(
                    item.event_ns - finished_ns
                )
            )

            incident.state_started_ns = started_ns
            incident.state_finished_ns = finished_ns

            return

        self.incidents.append(
            OOMIncident(
                container_id=state.container_id,
                observed_at=now,
                state_started_ns=started_ns,
                state_finished_ns=finished_ns
            )
        )

    def detect_container(
        self,
        result: LifecycleResult,
        now: float | None = None
    ) -> tuple[FailureEvent, ...]:

        if now is None:
            now = time.monotonic()

        outcomes = []

        if result.events_status == DockerStatus.AVAILABLE:

            for event in result.events:
                self.register_oom_event(event, now)

        if (
            result.state_status == DockerStatus.AVAILABLE
            and result.state is not None
        ):

            self.register_oom_state(
                result.state,
                now
            )

        for incident in self.incidents:

            if incident.emitted:
                continue

            has_event_evidence = (
                incident.event_ns is not None
            )

            if (
                not has_event_evidence
                and now - incident.observed_at
                < self.settlement_seconds
            ):
                continue

            source = (
                DetectionSource.DOCKER_EVENT
                if has_event_evidence
                else DetectionSource.DOCKER_INSPECT
            )

            outcomes.append(
                FailureEvent(
                    failure_type=FailureType.CONTAINER_OOM,
                    severity=Severity.CRITICAL,
                    detection_source=source,
                    correlation_scope=(
                        (
                            incident.container_id,
                            incident.state_started_ns
                        )
                        if incident.state_started_ns is not None
                        else None
                    ),
                    correlation_timestamp_ns=(
                        incident.state_finished_ns
                    )
                )
            )

            incident.emitted = True

        return tuple(outcomes)

    def detect_host(
        self,
        container_logs: ContainerLogs
    ) -> tuple[FailureEvent, ...]:

        if not self.enable_simulated_host_oom:
            return ()

        outcomes = []

        # Ignore incomplete lines from bounded log responses.
        lines = container_logs.logs.split("\n")[:-1]

        for line in lines:

            timestamp, separator, message = line.partition(" ")

            if not separator:
                continue

            if not self.HOST_OOM_PATTERN.fullmatch(
                message.strip()
            ):
                continue

            timestamp_ns = self.parse_timestamp(
                timestamp
            )

            if timestamp_ns is None:
                continue

            if timestamp_ns < self.started_at_ns:
                continue

            key = (
                container_logs.container_id,
                timestamp
            )

            if key in self.seen_host_signals:
                continue

            self.seen_host_signals[key] = None

            if len(self.seen_host_signals) > self.MAX_HISTORY:

                self.seen_host_signals.popitem(
                    last=False
                )

            outcomes.append(
                FailureEvent(
                    failure_type=FailureType.HOST_OOM,
                    severity=Severity.CRITICAL,
                    detection_source=(
                        DetectionSource.SIMULATED_HOST_EVENT
                    )
                )
            )

        return tuple(outcomes)