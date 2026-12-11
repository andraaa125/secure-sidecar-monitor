import json

import pytest
from pydantic import ValidationError

from alert_model import Alert
from failure_detector import FailureEvent
from alert_types import FailureType, Severity, DetectionSource


EXPECTED_FIELDS = {
    "schema_version",
    "alert_id",
    "timestamp",
    "service_id",
    "failure_type",
    "severity",
    "detection_source"
}


@pytest.fixture
def valid_alert():

    failure = FailureEvent(
        failure_type=FailureType.SERVICE_UNAVAILABLE,
        severity=Severity.WARNING,
        detection_source=DetectionSource.HTTP_HEALTH_CHECK
    )

    return Alert.from_failure("mock-vllm", failure)


@pytest.fixture
def valid_payload(valid_alert):

    return json.loads(valid_alert.to_json())


def test_valid_alert_schema(valid_payload):

    assert set(valid_payload) == EXPECTED_FIELDS

    validated = Alert.model_validate_json(
        json.dumps(valid_payload)
    )

    assert validated.service_id.value == "mock-vllm"


@pytest.mark.parametrize("field", sorted(EXPECTED_FIELDS))
def test_missing_required_field(valid_payload, field):

    del valid_payload[field]

    with pytest.raises(ValidationError):
        Alert.model_validate_json(
            json.dumps(valid_payload)
        )


@pytest.mark.parametrize(
    "field",
    [
        "raw_logs",
        "prompt",
        "model_output",
        "stack_trace",
        "error_message",
        "auth_token",
        "password",
        "unexpected_field"
    ]
)
def test_unexpected_fields_are_rejected(valid_payload, field):

    valid_payload[field] = "SYNTHETIC_CONFIDENTIAL_DATA"

    with pytest.raises(ValidationError):
        Alert.model_validate_json(
            json.dumps(valid_payload)
        )


@pytest.mark.parametrize(
    "field, value",
    [
        ("schema_version", "2.0"),
        ("alert_id", "invalid-uuid"),
        ("timestamp", "invalid-timestamp"),
        ("service_id", "unauthorized-service"),
        ("failure_type", "UNKNOWN_FAILURE"),
        ("severity", "UNKNOWN_SEVERITY"),
        ("detection_source", "UNKNOWN_SOURCE"),
        ("timestamp", "2026-12-11T21:00:00"),
        ("timestamp", "2026-12-11T21:00:00+02:00"),
        (
            "alert_id",
            "00000000-0000-0000-0000-000000000000"
        ),
        ("service_id", None),
        ("severity", 123),
        ("schema_version", 1.0)
    ]
)
def test_invalid_field_values(valid_payload, field, value):

    valid_payload[field] = value

    with pytest.raises(ValidationError):
        Alert.model_validate_json(
            json.dumps(valid_payload)
        )


def test_confidential_data_cannot_be_used_as_service_id(
    valid_payload
):

    valid_payload["service_id"] = (
        "SYNTHETIC_CONFIDENTIAL_DATA"
    )

    with pytest.raises(ValidationError):
        Alert.model_validate_json(
            json.dumps(valid_payload)
        )


def test_alert_is_immutable(valid_alert):

    with pytest.raises(ValidationError):
        valid_alert.service_id = "unauthorized-service"


def test_alert_ids_are_unique(valid_alert):

    failure = FailureEvent(
        failure_type=FailureType.SERVICE_UNAVAILABLE,
        severity=Severity.WARNING,
        detection_source=DetectionSource.HTTP_HEALTH_CHECK
    )

    second_alert = Alert.from_failure(
        "mock-vllm",
        failure
    )

    assert valid_alert.alert_id != second_alert.alert_id