import pytest

from alert_types import (
    FailureType,
    Severity,
    DetectionSource
)

from config import MonitorConfig

from metrics_monitor import (
    MetricsResult,
    MetricsSnapshot,
    MetricsStatus
)

from stall_detector import SilentStallDetector


EPOCH = ("a" * 64, "2026-12-18T10:00:00Z", 0)

RESTARTED_EPOCH = (
    "a" * 64,
    "2026-12-18T10:01:00Z",
    1
)

RECREATED_EPOCH = (
    "b" * 64,
    "2026-12-18T10:02:00Z",
    0
)


@pytest.fixture
def detector():

    return SilentStallDetector(
        threshold_seconds=30,
        max_sample_gap_seconds=13
    )


def observe(
    detector,
    timestamp,
    running=1,
    waiting=0,
    tokens=100,
    successful=10,
    healthy=True,
    epoch=EPOCH,
    comparable=True,
    counter_reset=False,
    status=MetricsStatus.AVAILABLE
):

    snapshot = None

    if status == MetricsStatus.AVAILABLE:

        snapshot = MetricsSnapshot(
            requests_running=running,
            requests_waiting=waiting,
            generation_tokens_total=tokens,
            request_success_total=successful,
            sampled_at=timestamp
        )

    result = MetricsResult(
        status=status,
        snapshot=snapshot,
        counter_reset=counter_reset,
        comparable=comparable
    )

    return detector.detect(
        result,
        healthy=healthy,
        service_epoch=epoch
    )


def test_stall_is_not_detected_before_threshold(detector):

    for timestamp in range(0, 30, 5):

        assert observe(
            detector,
            timestamp
        ) is None


def test_persistent_stall_generates_alert(detector):

    for timestamp in range(0, 30, 5):

        assert observe(
            detector,
            timestamp
        ) is None

    failure = observe(detector, 30)

    assert failure is not None

    assert failure.failure_type == FailureType.SILENT_STALL
    assert failure.severity == Severity.CRITICAL
    assert failure.detection_source == DetectionSource.METRICS


def test_continuous_stall_does_not_duplicate_alerts(detector):

    for timestamp in range(0, 30, 5):

        observe(detector, timestamp)

    assert observe(detector, 30) is not None

    for timestamp in range(35, 100, 5):

        assert observe(
            detector,
            timestamp
        ) is None


def test_idle_service_does_not_trigger_stall(detector):

    for timestamp in range(0, 100, 5):

        assert observe(
            detector,
            timestamp,
            running=0
        ) is None


def test_waiting_only_requests_do_not_trigger_stall(detector):

    for timestamp in range(0, 100, 5):

        assert observe(
            detector,
            timestamp,
            running=0,
            waiting=3
        ) is None


def test_normal_generation_progress_prevents_stall(detector):

    for timestamp in range(0, 100, 5):

        assert observe(
            detector,
            timestamp,
            tokens=100 + timestamp
        ) is None


def test_successful_request_progress_prevents_stall(detector):

    for timestamp in range(0, 100, 5):

        assert observe(
            detector,
            timestamp,
            successful=10 + timestamp
        ) is None


def test_progress_restarts_observation_period(detector):

    for timestamp in range(0, 25, 5):

        observe(detector, timestamp)

    assert observe(
        detector,
        25,
        tokens=150
    ) is None

    for timestamp in range(30, 55, 5):

        assert observe(
            detector,
            timestamp,
            tokens=150
        ) is None

    assert observe(
        detector,
        55,
        tokens=150
    ) is not None


def test_service_must_be_healthy(detector):

    for timestamp in range(0, 100, 5):

        assert observe(
            detector,
            timestamp,
            healthy=False
        ) is None


def test_container_identity_must_be_available(detector):

    for timestamp in range(0, 100, 5):

        assert observe(
            detector,
            timestamp,
            epoch=None
        ) is None


@pytest.mark.parametrize(
    "status",
    [
        MetricsStatus.MISSING,
        MetricsStatus.MALFORMED,
        MetricsStatus.TOO_LARGE,
        MetricsStatus.HTTP_ERROR,
        MetricsStatus.TIMEOUT,
        MetricsStatus.UNREACHABLE
    ]
)
def test_missing_or_unavailable_metrics_reset_observation(
    detector,
    status
):

    for timestamp in range(0, 25, 5):

        observe(detector, timestamp)

    assert observe(
        detector,
        25,
        status=status
    ) is None

    for timestamp in range(30, 60, 5):

        assert observe(
            detector,
            timestamp
        ) is None

    assert observe(detector, 60) is not None


def test_counter_reset_restarts_observation(detector):

    for timestamp in range(0, 25, 5):

        observe(detector, timestamp)

    assert observe(
        detector,
        25,
        tokens=0,
        successful=0,
        counter_reset=True,
        comparable=False
    ) is None

    for timestamp in range(30, 55, 5):

        assert observe(
            detector,
            timestamp,
            tokens=0,
            successful=0
        ) is None

    assert observe(
        detector,
        55,
        tokens=0,
        successful=0
    ) is not None


def test_noncomparable_samples_reset_observation(detector):

    for timestamp in range(0, 25, 5):

        observe(detector, timestamp)

    assert observe(
        detector,
        25,
        comparable=False
    ) is None

    for timestamp in range(30, 55, 5):

        assert observe(
            detector,
            timestamp
        ) is None

    assert observe(detector, 55) is not None


@pytest.mark.parametrize(
    "new_epoch",
    [
        RESTARTED_EPOCH,
        RECREATED_EPOCH
    ]
)
def test_restart_or_recreation_resets_observation(
    detector,
    new_epoch
):

    for timestamp in range(0, 25, 5):

        observe(detector, timestamp)

    assert observe(
        detector,
        25,
        epoch=new_epoch
    ) is None

    for timestamp in range(30, 55, 5):

        assert observe(
            detector,
            timestamp,
            epoch=new_epoch
        ) is None

    assert observe(
        detector,
        55,
        epoch=new_epoch
    ) is not None


def test_long_sampling_gap_resets_observation(detector):

    observe(detector, 0)
    observe(detector, 5)
    observe(detector, 10)

    assert observe(detector, 40) is None

    for timestamp in range(45, 70, 5):

        assert observe(
            detector,
            timestamp
        ) is None

    assert observe(detector, 70) is not None


def test_repeated_stall_after_recovery(detector):

    for timestamp in range(0, 30, 5):

        observe(detector, timestamp)

    assert observe(detector, 30) is not None

    assert observe(
        detector,
        35,
        tokens=150
    ) is None

    assert detector.alerted is False

    for timestamp in range(40, 65, 5):

        assert observe(
            detector,
            timestamp,
            tokens=150
        ) is None

    assert observe(
        detector,
        65,
        tokens=150
    ) is not None


def test_idle_state_clears_previous_stall(detector):

    for timestamp in range(0, 30, 5):

        observe(detector, timestamp)

    assert observe(detector, 30) is not None

    assert observe(
        detector,
        35,
        running=0
    ) is None

    assert detector.alerted is False

    for timestamp in range(40, 70, 5):

        assert observe(
            detector,
            timestamp
        ) is None

    assert observe(detector, 70) is not None


def test_custom_stall_threshold():

    detector = SilentStallDetector(
        threshold_seconds=10,
        max_sample_gap_seconds=13
    )

    assert observe(detector, 0) is None
    assert observe(detector, 5) is None
    assert observe(detector, 10) is not None


def test_default_configured_threshold(monkeypatch):

    monkeypatch.delenv(
        "STALL_THRESHOLD_SECONDS",
        raising=False
    )

    config = MonitorConfig.from_env()

    assert config.stall_threshold_seconds == 30.0


def test_threshold_from_environment(monkeypatch):

    monkeypatch.setenv(
        "STALL_THRESHOLD_SECONDS",
        "45"
    )

    config = MonitorConfig.from_env()

    assert config.stall_threshold_seconds == 45.0


@pytest.mark.parametrize(
    "invalid_threshold",
    ["0", "-1", "nan", "inf", "invalid"]
)
def test_invalid_configured_threshold(
    monkeypatch,
    invalid_threshold
):

    monkeypatch.setenv(
        "STALL_THRESHOLD_SECONDS",
        invalid_threshold
    )

    with pytest.raises(ValueError):

        MonitorConfig.from_env()