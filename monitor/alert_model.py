from datetime import datetime, timezone, timedelta
from typing import Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    field_validator,
)

from alert_types import (
    FailureType,
    Severity,
    DetectionSource,
    ServiceId,
)

from failure_detector import FailureEvent


class Alert(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        hide_input_in_errors=True
    )

    schema_version: Literal["1.0"]
    alert_id: UUID
    timestamp: datetime
    service_id: ServiceId
    failure_type: FailureType
    severity: Severity
    detection_source: DetectionSource

    @field_validator("alert_id")
    @classmethod
    def validate_alert_id(cls, value: UUID) -> UUID:

        if value.version != 4:
            raise ValueError("Alert ID must be a UUID version 4.")

        return value

    @field_validator("timestamp")
    @classmethod
    def validate_timestamp(
        cls,
        value: datetime
    ) -> datetime:

        if (
            value.tzinfo is None
            or value.utcoffset() != timedelta(0)
        ):
            raise ValueError("Timestamp must use UTC.")

        return value

    @classmethod
    def from_failure(
        cls,
        service_id: str,
        failure: FailureEvent
    ):

        return cls(
            schema_version="1.0",
            alert_id=uuid4(),
            timestamp=datetime.now(timezone.utc),
            service_id=ServiceId(service_id),
            failure_type=failure.failure_type,
            severity=failure.severity,
            detection_source=failure.detection_source
        )

    def to_json(self) -> str:
        return self.model_dump_json()