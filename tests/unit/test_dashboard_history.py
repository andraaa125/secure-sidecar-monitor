import json

from dashboard.history import History
from alert_model import Alert
from alert_types import FailureType, Severity, DetectionSource
from failure_detector import FailureEvent


def test_history_deduplicates_and_preserves_delivery(tmp_path):
    history = History(tmp_path / "incidents.sqlite3")
    alert = Alert.from_failure(
        "mock-vllm",
        FailureEvent(
            failure_type=FailureType.GPU_OOM,
            severity=Severity.CRITICAL,
            detection_source=DetectionSource.APPLICATION_LOG
        )
    )
    stamp = "2026-12-18T20:38:42.000000000Z"
    line = f"{stamp} 2026-12-18 20:38:42,559 | INFO | Structured alert: {alert.to_json()}"

    try:
        history.ingest(line)
        history.ingest(line)
        history.ingest(
            f"{stamp} 2026-12-18 20:38:42,559 | INFO | Delivery attempt: 1 | "
            f"Channel: email | Alert ID: {alert.alert_id} | Result: DELIVERED"
        )
        invalid = alert.model_dump(mode="json")
        invalid["prompt"] = "SYNTHETIC_CONFIDENTIAL_CONTENT"
        history.ingest(
            f"{stamp} 2026-12-18 20:38:42,559 | INFO | Structured alert: "
            + json.dumps(invalid)
        )
        state = history.snapshot()
        assert state["total"] == 1
        assert state["email_accepted"] == 1
        assert state["timeline"][0]["email_status"] == "DELIVERED"
        assert "SYNTHETIC_CONFIDENTIAL_CONTENT" not in json.dumps(state)
    finally:
        history.close()
