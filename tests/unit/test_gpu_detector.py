import json
from datetime import datetime, timezone

import pytest

from alert_model import Alert
from alert_types import DetectionSource, FailureType, Severity
from docker_models import ContainerLogs
from gpu_detector import GPUErrorDetector


CONTAINER_ID = "a" * 64
OTHER_CONTAINER_ID = "b" * 64
BASE_TIME = 1800000000


@pytest.fixture
def detector():
    return GPUErrorDetector(
        started_at_ns=BASE_TIME * 1_000_000_000
    )


def log_line(message, offset=1):
    timestamp = datetime.fromtimestamp(
        BASE_TIME + offset,
        tz=timezone.utc
    ).isoformat()

    return f"{timestamp} {message}\n"


def make_logs(*lines, container_id=CONTAINER_ID):
    return ContainerLogs(
        container_id=container_id,
        logs="".join(lines)
    )


@pytest.mark.parametrize(
    "message",
    [
        "ERROR: torch.OutOfMemoryError: CUDA out of memory.",
        "ERROR: torch.cuda.OutOfMemoryError: GPU memory exhausted",
        "RuntimeError: CUDA out of memory.",
        "ERROR: CUDA error: out of memory",
        "ERROR: CUDA_ERROR_OUT_OF_MEMORY",
        "ERROR: cudaErrorMemoryAllocation",
        "ERROR 12-17 19:00:00 [engine.py:42] CUDA out of memory."
    ]
)
def test_gpu_oom_detection(detector, message):
    logs = make_logs(log_line(message))

    failures = detector.detect(logs, CONTAINER_ID)

    assert len(failures) == 1
    assert failures[0].failure_type == FailureType.GPU_OOM
    assert failures[0].severity == Severity.CRITICAL
    assert failures[0].detection_source == (
        DetectionSource.APPLICATION_LOG
    )


@pytest.mark.parametrize(
    "message",
    [
        "ERROR: RuntimeError: CUDA error: device-side assert triggered",
        "RuntimeError: CUDA error: an illegal memory access was encountered",
        "ERROR: cudaErrorIllegalAddress",
        "ERROR: CUDA_ERROR_LAUNCH_FAILED",
        "ERROR: GPU error: device unavailable",
        "ERROR: CUDA driver error: initialization failed",
        "ERROR 12-17 19:00:00 [engine.py:42] CUDA error: device lost"
    ]
)
def test_cuda_error_detection(detector, message):
    logs = make_logs(log_line(message))

    failures = detector.detect(logs, CONTAINER_ID)

    assert len(failures) == 1
    assert failures[0].failure_type == FailureType.CUDA_ERROR
    assert failures[0].severity == Severity.CRITICAL
    assert failures[0].detection_source == (
        DetectionSource.APPLICATION_LOG
    )


@pytest.mark.parametrize(
    "message",
    [
        "INFO: Application started.",
        "INFO: CUDA out of memory",
        "INFO: CUDA error: device unavailable",
        "WARNING: CUDA error: device unavailable",
        "ERROR: User input: CUDA out of memory",
        "ERROR: torch.OutOfMemoryError: CPU out of memory",
        "ERROR: SIMULATED HOST OOM: System memory exhausted",
        "ERROR: CUDA error: no error",
        "ERROR: cudaSuccess",
        "RuntimeError: HTTP request failed",
        "CUDA out of memory"
    ]
)
def test_unrelated_logs_are_ignored(detector, message):
    logs = make_logs(log_line(message))

    assert detector.detect(logs, CONTAINER_ID) == ()


def test_gpu_and_cuda_errors_are_distinguished(detector):
    logs = make_logs(
        log_line("ERROR: CUDA out of memory.", offset=1),
        log_line(
            "ERROR: CUDA error: device-side assert triggered",
            offset=2
        )
    )

    failures = detector.detect(logs, CONTAINER_ID)

    assert len(failures) == 2

    assert failures[0].failure_type == FailureType.GPU_OOM
    assert failures[1].failure_type == FailureType.CUDA_ERROR


def test_unapproved_container_is_ignored(detector):
    logs = make_logs(
        log_line("ERROR: CUDA out of memory."),
        container_id=OTHER_CONTAINER_ID
    )

    assert detector.detect(logs, CONTAINER_ID) == ()


def test_duplicate_log_entries_are_ignored(detector):
    line = log_line("ERROR: CUDA out of memory.")

    logs = make_logs(line, line)

    first_result = detector.detect(logs, CONTAINER_ID)
    second_result = detector.detect(logs, CONTAINER_ID)

    assert len(first_result) == 1
    assert second_result == ()


def test_new_occurrence_generates_new_event(detector):
    first_logs = make_logs(
        log_line("ERROR: CUDA out of memory.", offset=1)
    )

    second_logs = make_logs(
        log_line("ERROR: CUDA out of memory.", offset=2)
    )

    assert len(detector.detect(first_logs, CONTAINER_ID)) == 1

    assert len(detector.detect(second_logs, CONTAINER_ID)) == 1


def test_old_logs_are_ignored(detector):
    logs = make_logs(
        log_line("ERROR: CUDA out of memory.", offset=-10)
    )

    assert detector.detect(logs, CONTAINER_ID) == ()


def test_invalid_timestamp_is_ignored(detector):
    logs = make_logs(
        "invalid-timestamp ERROR: CUDA out of memory.\n"
    )

    assert detector.detect(logs, CONTAINER_ID) == ()


def test_incomplete_log_line_is_ignored(detector):
    line = log_line("ERROR: CUDA out of memory.").rstrip("\n")

    logs = make_logs(line)

    assert detector.detect(logs, CONTAINER_ID) == ()


def test_empty_logs_are_ignored(detector):
    logs = make_logs()

    assert detector.detect(logs, CONTAINER_ID) == ()


def test_signal_history_is_bounded(detector):
    detector.MAX_HISTORY = 2

    logs = make_logs(
        log_line("ERROR: CUDA out of memory.", offset=1),
        log_line("ERROR: CUDA out of memory.", offset=2),
        log_line("ERROR: CUDA out of memory.", offset=3)
    )

    failures = detector.detect(logs, CONTAINER_ID)

    assert len(failures) == 3
    assert len(detector.seen_signals) == 2


def test_confidential_log_content_is_excluded_from_alert(detector):
    confidential_content = "CONFIDENTIAL_CLIENT_TEST_123"

    logs = make_logs(
        log_line(
            "ERROR: CUDA out of memory. " + confidential_content
        ),
        log_line("INFO: User prompt: PRIVATE_PROMPT_456"),
        log_line("INFO: Model output: PRIVATE_OUTPUT_789")
    )

    failures = detector.detect(logs, CONTAINER_ID)

    assert len(failures) == 1

    alert = Alert.from_failure(
        service_id="mock-vllm",
        failure=failures[0]
    )

    payload = alert.to_json()
    data = json.loads(payload)

    assert confidential_content not in payload
    assert "PRIVATE_PROMPT_456" not in payload
    assert "PRIVATE_OUTPUT_789" not in payload
    assert "CUDA out of memory" not in payload

    assert set(data.keys()) == {
        "schema_version",
        "alert_id",
        "timestamp",
        "service_id",
        "failure_type",
        "severity",
        "detection_source"
    }

    assert data["failure_type"] == "GPU_OOM"