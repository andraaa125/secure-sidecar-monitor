import json

import pytest

from delivery_control import ChannelControl


def test_normal_mode_preserves_existing_configuration():
    assert ChannelControl().enabled("email")


def test_dashboard_mode_fails_closed(tmp_path):
    control = ChannelControl(str(tmp_path / "settings.json"))
    assert not control.enabled("email")


@pytest.mark.parametrize("data", [
    {},
    {"schema_version": 1, "email": "true", "sms": False},
    {"schema_version": 1, "email": True, "sms": 1},
    {"schema_version": True, "email": True, "sms": False},
    {"schema_version": 1, "email": True, "sms": False, "recipient": "other@example.test"},
])
def test_invalid_settings_rejected(tmp_path, data):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not ChannelControl(str(path)).enabled("email")


def test_runtime_toggle(tmp_path):
    path = tmp_path / "settings.json"
    control = ChannelControl(str(path))
    path.write_text('{"schema_version":1,"email":true,"sms":false}', encoding="ascii")
    assert control.enabled("email")
    assert not control.enabled("sms")
    assert not control.enabled("webhook")
    path.write_text('{"schema_version":1,"email":false,"sms":false}', encoding="ascii")
    assert not control.enabled("email")


def test_delivery_service_respects_live_switch(tmp_path, monkeypatch):
    from threading import Event
    from alert_delivery import AlertDeliveryService, DeliveryResult, QueueStatus
    from delivery_config import DeliveryConfig, ChannelName
    from alert_model import Alert
    from alert_types import DetectionSource, FailureType, Severity
    from failure_detector import FailureEvent

    path = tmp_path / "channels.json"
    monkeypatch.setenv("ALERT_CHANNEL_CONTROL_FILE", str(path))

    class Channel:
        name = ChannelName.EMAIL
        destination = "recipient@example.test"

        def __init__(self):
            self.called = Event()
            self.calls = 0

        def send(self, alert):
            self.calls += 1
            self.called.set()
            return DeliveryResult.DELIVERED

    channel = Channel()
    service = AlertDeliveryService(
        DeliveryConfig(
            email_recipient=channel.destination,
            authorized_email_recipient=channel.destination
        ),
        channels=(channel,),
    )
    alert = Alert.from_failure(
        "mock-vllm",
        FailureEvent(
            failure_type=FailureType.GPU_OOM,
            severity=Severity.CRITICAL,
            detection_source=DetectionSource.APPLICATION_LOG
        )
    )
    service.start()
    try:
        path.write_text('{"schema_version":1,"email":false,"sms":false}', encoding="ascii")
        assert service.submit(alert)[ChannelName.EMAIL] == QueueStatus.DISABLED
        path.write_text('{"schema_version":1,"email":true,"sms":false}', encoding="ascii")
        assert service.submit(alert)[ChannelName.EMAIL] == QueueStatus.QUEUED
        assert channel.called.wait(2)
        path.write_text('{"schema_version":1,"email":false,"sms":false}', encoding="ascii")
        assert service.submit(alert)[ChannelName.EMAIL] == QueueStatus.DISABLED
        service.deliver(ChannelName.EMAIL, alert)
        assert channel.calls == 1
    finally:
        service.stop()
