import re
import time

from collections import OrderedDict
from datetime import datetime

from alert_types import (
    FailureType,
    Severity,
    DetectionSource
)

from docker_models import ContainerLogs

from failure_detector import FailureEvent


class GPUErrorDetector:

    MAX_HISTORY = 4096

    ERROR_PREFIX = re.compile(
        r"^ERROR(?:\s*:\s*|"
        r"\s+\d{2}-\d{2}\s+"
        r"\d{2}:\d{2}:\d{2}"
        r"(?:[.,]\d+)?\s+"
        r"\[[^\]\r\n]{1,200}\]\s+)"
    )

    EXCEPTION_PREFIX = re.compile(
        r"^(?P<name>"
        r"torch\.cuda\.OutOfMemoryError|"
        r"torch\.OutOfMemoryError|"
        r"OutOfMemoryError|"
        r"RuntimeError|"
        r"CUDAError"
        r"):\s*"
    )

    GPU_OOM_PATTERN = re.compile(
        r"^(?:"
        r"(?:CUDA|GPU) out of memory\b|"
        r"(?:CUDA(?: driver)?|GPU) error:"
        r"\s*out of memory\b|"
        r"CUDA_ERROR_OUT_OF_MEMORY\b|"
        r"cudaErrorMemoryAllocation\b"
        r")",
        re.IGNORECASE
    )

    CUDA_ERROR_PATTERN = re.compile(
        r"^(?:"
        r"CUDA_ERROR_ILLEGAL_ADDRESS|"
        r"CUDA_ERROR_LAUNCH_FAILED|"
        r"CUDA_ERROR_LAUNCH_TIMEOUT|"
        r"CUDA_ERROR_ASSERT|"
        r"CUDA_ERROR_UNKNOWN|"
        r"cudaErrorIllegalAddress|"
        r"cudaErrorLaunchFailure|"
        r"cudaErrorLaunchTimeout|"
        r"cudaErrorAssert|"
        r"cudaErrorInitializationError|"
        r"cudaErrorInsufficientDriver"
        r")\b",
        re.IGNORECASE
    )

    GENERIC_GPU_ERROR = re.compile(
        r"^(?:CUDA(?: driver)?|GPU) error:\s*(.+)$",
        re.IGNORECASE
    )

    def __init__(
        self,
        started_at_ns: int | None = None
    ):

        self.started_at_ns = (
            time.time_ns()
            if started_at_ns is None
            else started_at_ns
        )

        self.seen_signals = OrderedDict()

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

    def classify(
        self,
        message: str
    ) -> FailureType | None:

        message = message.strip()

        error_prefix = self.ERROR_PREFIX.match(
            message
        )

        if error_prefix:

            message = message[
                error_prefix.end():
            ].strip()

        exception = self.EXCEPTION_PREFIX.match(
            message
        )

        if exception:

            name = exception.group("name")

            message = message[
                exception.end():
            ].strip()

            if name == "torch.cuda.OutOfMemoryError":

                return FailureType.GPU_OOM

        # Do not classify arbitrary text as an application error.
        if error_prefix is None and exception is None:

            return None

        # GPU OOM has priority over generic CUDA errors.
        if self.GPU_OOM_PATTERN.match(message):

            return FailureType.GPU_OOM

        if self.CUDA_ERROR_PATTERN.match(message):

            return FailureType.CUDA_ERROR

        generic_error = self.GENERIC_GPU_ERROR.match(
            message
        )

        if generic_error:

            detail = (
                generic_error.group(1)
                .strip()
                .lower()
                .rstrip(".")
            )

            if detail not in {
                "",
                "no error",
                "success",
                "none",
                "0"
            }:

                return FailureType.CUDA_ERROR

        return None

    def detect(
        self,
        container_logs: ContainerLogs,
        expected_container_id: str
    ) -> tuple[FailureEvent, ...]:

        # Process logs only from the currently monitored container.
        if (
            container_logs.container_id
            != expected_container_id
        ):

            return ()

        outcomes = []

        # Ignore incomplete log lines.
        lines = container_logs.logs.split("\n")[:-1]

        for line in lines:

            timestamp, separator, message = line.partition(" ")

            if not separator:
                continue

            timestamp_ns = self.parse_timestamp(
                timestamp
            )

            if timestamp_ns is None:
                continue

            if timestamp_ns < self.started_at_ns:
                continue

            failure_type = self.classify(message)

            if failure_type is None:
                continue

            key = (
                container_logs.container_id,
                timestamp,
                failure_type
            )

            if key in self.seen_signals:
                continue

            self.seen_signals[key] = None

            if len(self.seen_signals) > self.MAX_HISTORY:

                self.seen_signals.popitem(
                    last=False
                )

            outcomes.append(
                FailureEvent(
                    failure_type=failure_type,
                    severity=Severity.CRITICAL,
                    detection_source=(
                        DetectionSource.APPLICATION_LOG
                    )
                )
            )

        return tuple(outcomes)