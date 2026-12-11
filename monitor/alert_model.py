from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from uuid import uuid4
import json

from failure_detector import FailureEvent


@dataclass(frozen=True)
class Alert:
    schema_version: str
    alert_id: str
    timestamp: str
    service_id: str
    failure_type: str
    severity: str
    detection_source: str

    @classmethod
    def from_failure(
        cls,
        service_id: str,
        failure: FailureEvent
    ):
        return cls(
            schema_version="1.0",
            alert_id=str(uuid4()),
            timestamp=datetime.now(timezone.utc).isoformat(),
            service_id=service_id,
            failure_type=failure.failure_type.value,
            severity=failure.severity.value,
            detection_source=failure.detection_source.value
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self))