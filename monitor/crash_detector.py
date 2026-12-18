import time

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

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

from failure_detector import FailureEvent


class TerminationType(str, Enum):
    NORMAL_SHUTDOWN = "NORMAL_SHUTDOWN"
    SERVICE_CRASH = "SERVICE_CRASH"
    UNKNOWN_TERMINATION = "UNKNOWN_TERMINATION"
    OOM_TERMINATION = "OOM_TERMINATION"


@dataclass(frozen=True)
class TerminationResult:
    classification: TerminationType
    exit_code: int | None
    failure: FailureEvent | None = None


@dataclass
class PendingTermination:
    container_id: str
    timestamp_nano: int
    observed_at: float

    event: DockerEvent | None = None
    state: ContainerState | None = None

    evidence_incomplete: bool = False


class CrashDetector:

    MAX_EVENT_HISTORY = 4096
    MAX_PENDING_TERMINATIONS = 4096

    EVENT_TOLERANCE_NS = 5_000_000_000
    STATE_TOLERANCE_NS = 1_000_000_000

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

        self.previous_state: ContainerState | None = None

        self.pending: list[PendingTermination] = []

        self.event_history = OrderedDict()

        self.events_gap = False

    @staticmethod
    def parse_timestamp(value: str) -> int | None:

        try:
            parsed = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

            if parsed.tzinfo is None:
                return None

            return int(parsed.timestamp() * 1_000_000_000)

        except (ValueError, OverflowError, OSError):
            return None

    @staticmethod
    def is_termination(
        previous: ContainerState,
        current: ContainerState
    ) -> bool:

        return (
            previous.container_id == current.container_id
            and previous.running
            and not current.running
            and current.status in {
                ContainerStatus.EXITED,
                ContainerStatus.DEAD
            }
        )

    def state_matches_event(
        self,
        state: ContainerState,
        event: DockerEvent
    ) -> bool:

        if state.container_id != event.container_id:
            return False

        if state.running:
            return False

        if state.status not in {
            ContainerStatus.EXITED,
            ContainerStatus.DEAD
        }:
            return False

        finished_at = self.parse_timestamp(
            state.finished_at
        )

        started_at = self.parse_timestamp(
            state.started_at
        )

        if finished_at is None or started_at is None:
            return False

        if finished_at < started_at:
            return False

        if event.timestamp_nano < started_at:
            return False

        return (
            abs(finished_at - event.timestamp_nano)
            <= self.STATE_TOLERANCE_NS
        )

    def register_event(
        self,
        event: DockerEvent,
        now: float
    ):

        key = (
            event.container_id,
            event.action,
            event.timestamp_nano
        )

        if key in self.event_history:
            return

        self.event_history[key] = event

        if len(self.event_history) > self.MAX_EVENT_HISTORY:

            self.event_history.popitem(last=False)

            for pending in self.pending:
                pending.evidence_incomplete = True

        if event.action != DockerEventAction.DIE:
            return

        # Do not generate alerts for historical terminations.
        if event.timestamp_nano < self.started_at_ns:
            return

        # Match a termination previously observed through Inspect.
        matching = [
            pending
            for pending in self.pending
            if (
                pending.event is None
                and pending.state is not None
                and self.state_matches_event(
                    pending.state,
                    event
                )
            )
        ]

        if matching:

            pending = min(
                matching,
                key=lambda item: abs(
                    item.timestamp_nano - event.timestamp_nano
                )
            )

            pending.event = event
            pending.timestamp_nano = event.timestamp_nano
            pending.observed_at = now

            pending.evidence_incomplete |= self.events_gap

            return

        self.pending.append(
            PendingTermination(
                container_id=event.container_id,
                timestamp_nano=event.timestamp_nano,
                observed_at=now,
                event=event,
                evidence_incomplete=self.events_gap
            )
        )

    def register_state(
        self,
        current: ContainerState,
        now: float
    ):

        if current.running:

            self.previous_state = current
            return

        matching = [
            pending
            for pending in self.pending
            if (
                pending.event is not None
                and self.state_matches_event(
                    current,
                    pending.event
                )
            )
        ]

        if matching:

            finished_at = self.parse_timestamp(
                current.finished_at
            )

            pending = min(
                matching,
                key=lambda item: abs(
                    item.timestamp_nano - finished_at
                )
            )

            pending.state = current

        elif (
            self.previous_state is not None
            and self.is_termination(
                self.previous_state,
                current
            )
        ):

            finished_at = self.parse_timestamp(
                current.finished_at
            )

            already_observed = any(
                event.action == DockerEventAction.DIE
                and self.state_matches_event(current, event)
                for event in self.event_history.values()
            )

            if (
                finished_at is not None
                and finished_at >= self.started_at_ns
                and not already_observed
            ):

                self.pending.append(
                    PendingTermination(
                        container_id=current.container_id,
                        timestamp_nano=finished_at,
                        observed_at=now,
                        state=current,
                        evidence_incomplete=self.events_gap
                    )
                )

        self.previous_state = current

    def relevant_events(
        self,
        pending: PendingTermination
    ) -> tuple[DockerEvent, ...]:

        timestamp = pending.timestamp_nano

        lower_bound = (
            timestamp - self.EVENT_TOLERANCE_NS
        )

        upper_bound = (
            timestamp + self.EVENT_TOLERANCE_NS
        )

        events = [
            event
            for event in self.event_history.values()
            if event.container_id == pending.container_id
        ]

        # Separate events belonging to different container runs.
        for event in events:

            event_time = event.timestamp_nano

            if event.action in {
                DockerEventAction.START,
                DockerEventAction.DIE
            }:

                if event_time < timestamp:

                    lower_bound = max(
                        lower_bound,
                        event_time + 1
                    )

                elif event_time > timestamp:

                    upper_bound = min(
                        upper_bound,
                        event_time - 1
                    )

        if pending.state is not None:

            started_at = self.parse_timestamp(
                pending.state.started_at
            )

            if started_at is not None:

                lower_bound = max(
                    lower_bound,
                    started_at
                )

        return tuple(
            event
            for event in events
            if (
                lower_bound
                <= event.timestamp_nano
                <= upper_bound
            )
        )

    def classify(
        self,
        pending: PendingTermination
    ) -> TerminationResult:

        state = pending.state
        event = pending.event

        actions = {
            item.action
            for item in self.relevant_events(pending)
        }

        exit_code = (
            event.exit_code
            if event is not None
            else None
        )

        if exit_code is None and state is not None:
            exit_code = state.exit_code

        # OOM termination is handled separately.
        if (
            (state is not None and state.oom_killed)
            or DockerEventAction.OOM in actions
        ):

            return TerminationResult(
                classification=TerminationType.OOM_TERMINATION,
                exit_code=exit_code
            )

        if (
            pending.evidence_incomplete
            or event is None
            or exit_code is None
        ):

            return TerminationResult(
                classification=TerminationType.UNKNOWN_TERMINATION,
                exit_code=exit_code
            )

        # Conflicting evidence must not produce a crash alert.
        if (
            state is not None
            and event.exit_code is not None
            and event.exit_code != state.exit_code
        ):

            return TerminationResult(
                classification=TerminationType.UNKNOWN_TERMINATION,
                exit_code=exit_code
            )

        if (
            exit_code == 0
            and DockerEventAction.STOP in actions
        ):

            return TerminationResult(
                classification=TerminationType.NORMAL_SHUTDOWN,
                exit_code=exit_code
            )

        administrative_actions = {
            DockerEventAction.STOP,
            DockerEventAction.KILL,
            DockerEventAction.RESTART,
            DockerEventAction.DESTROY
        }

        if actions.intersection(administrative_actions):

            return TerminationResult(
                classification=TerminationType.UNKNOWN_TERMINATION,
                exit_code=exit_code
            )

        if not 1 <= exit_code <= 125:

            return TerminationResult(
                classification=TerminationType.UNKNOWN_TERMINATION,
                exit_code=exit_code
            )

        detection_source = (
            DetectionSource.DOCKER_INSPECT
            if state is not None
            else DetectionSource.DOCKER_EVENT
        )

        started_ns = (
            self.parse_timestamp(state.started_at)
            if state is not None
            else None
        )

        return TerminationResult(
            classification=TerminationType.SERVICE_CRASH,
            exit_code=exit_code,
            failure=FailureEvent(
                failure_type=FailureType.SERVICE_CRASH,
                severity=Severity.CRITICAL,
                detection_source=detection_source,
                correlation_scope=(
                    (pending.container_id, started_ns)
                    if started_ns is not None
                    else None
                ),
                correlation_timestamp_ns=pending.timestamp_nano
            )
        )

    def detect(
        self,
        result: LifecycleResult,
        now: float | None = None
    ) -> tuple[TerminationResult, ...]:

        if now is None:
            now = time.monotonic()

        outcomes = []

        if result.events_status == DockerStatus.AVAILABLE:

            for event in sorted(
                result.events,
                key=lambda item: item.timestamp_nano
            ):

                self.register_event(event, now)

            self.events_gap = False

        else:

            self.events_gap = True

            for pending in self.pending:
                pending.evidence_incomplete = True

        if (
            result.state_status == DockerStatus.AVAILABLE
            and result.state is not None
        ):

            self.register_state(result.state, now)

        else:

            self.previous_state = None

        # Bound memory usage during unexpected event bursts.
        while (
            len(self.pending)
            > self.MAX_PENDING_TERMINATIONS
        ):

            pending = self.pending.pop(0)
            pending.evidence_incomplete = True

            outcomes.append(
                self.classify(pending)
            )

        remaining = []

        for pending in self.pending:

            if (
                now - pending.observed_at
                >= self.settlement_seconds
            ):

                outcomes.append(
                    self.classify(pending)
                )

            else:

                remaining.append(pending)

        self.pending = remaining

        return tuple(outcomes)