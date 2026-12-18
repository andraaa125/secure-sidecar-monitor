import logging
import time

from threading import Event

import pytest

from alert_delivery import (
    AlertDeliveryService,
    DeliveryResult,
    QueueStatus,
)

from delivery_config import (
    DeliveryConfig,
    ChannelName,
)

from alert_model import Alert

from alert_types import (
    FailureType,
    Severity,
    DetectionSource,
)

from failure_detector import FailureEvent


WEBHOOK_URL = "https://alerts.example.test/alerts"
EMAIL_ADDRESS = "recipient@example.test"


def make_alert():

    return Alert.from_failure(
        "mock-vllm",
        FailureEvent(
            failure_type=FailureType.SERVICE_CRASH,
            severity=Severity.CRITICAL,
            detection_source=DetectionSource.DOCKER_INSPECT
        )
    )


def make_config(**overrides):

    values = {
        "webhook_url": WEBHOOK_URL,
        "authorized_webhook_url": WEBHOOK_URL,
        "queue_capacity": 5,
        "max_attempts": 3,
        "retry_delay_seconds": 0.01,
        "shutdown_timeout_seconds": 1.0,
    }

    values.update(overrides)

    return DeliveryConfig(**values)


def wait_until(predicate, timeout=3.0):

    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:

        if predicate():
            return

        time.sleep(0.01)

    assert predicate(), "Expected condition was not reached."


class FakeChannel:

    def __init__(
        self,
        results=None,
        name=ChannelName.WEBHOOK,
        destination=WEBHOOK_URL
    ):

        self.name = name
        self.destination = destination
        self.results = list(
            results or [DeliveryResult.DELIVERED]
        )

        self.calls = []

    def send(self, alert):

        self.calls.append(alert.alert_id)

        if self.results:
            return self.results.pop(0)

        return DeliveryResult.DELIVERED


class BlockingChannel(FakeChannel):

    def __init__(self):

        super().__init__()

        self.entered = Event()
        self.release = Event()

    def send(self, alert):

        self.calls.append(alert.alert_id)

        self.entered.set()
        self.release.wait(timeout=5)

        return DeliveryResult.DELIVERED


class ExceptionChannel(FakeChannel):

    def send(self, alert):

        self.calls.append(alert.alert_id)

        raise RuntimeError(
            "SYNTHETIC_CONFIDENTIAL_CREDENTIAL"
        )


@pytest.fixture
def services():

    instances = []

    yield instances

    for service in instances:
        service.stop()


def start_service(services, config, *channels):

    service = AlertDeliveryService(
        config=config,
        channels=channels
    )

    services.append(service)

    service.start()

    return service


def test_delivery_disabled_by_default():

    config = DeliveryConfig()

    assert config.enabled_destinations() == {}


def test_disabled_service_accepts_alert(services):

    service = start_service(
        services,
        DeliveryConfig()
    )

    assert service.submit(make_alert()) == {}


def test_authorized_webhook_configuration():

    config = make_config()

    assert config.enabled_destinations() == {
        ChannelName.WEBHOOK: WEBHOOK_URL
    }


def test_unauthorized_webhook_rejected():

    with pytest.raises(ValueError):

        make_config(
            authorized_webhook_url=(
                "https://other.example.test/alerts"
            )
        )


@pytest.mark.parametrize(
    "url",
    [
        "http://alerts.example.test/alerts",
        "https://user:password@example.test/alerts",
        "https://example.test/alerts?token=secret",
        "https://example.test/alerts#fragment",
        "https://example.test:99999/alerts",
        "https://example.test/\nalerts",
        "https://",
    ]
)
def test_invalid_webhook_urls_rejected(url):

    with pytest.raises(ValueError):

        make_config(
            webhook_url=url,
            authorized_webhook_url=url
        )


def test_authorized_email_configuration():

    config = DeliveryConfig(
        email_recipient=EMAIL_ADDRESS,
        authorized_email_recipient=EMAIL_ADDRESS
    )

    assert config.enabled_destinations() == {
        ChannelName.EMAIL: EMAIL_ADDRESS
    }


def test_unauthorized_email_rejected():

    with pytest.raises(ValueError):

        DeliveryConfig(
            email_recipient=EMAIL_ADDRESS,
            authorized_email_recipient=(
                "other@example.test"
            )
        )


@pytest.mark.parametrize(
    "address",
    [
        "invalid-address",
        "first@example.test,second@example.test",
        "recipient@example.test\r\nBcc: other@example.test",
    ]
)
def test_invalid_email_rejected(address):

    with pytest.raises(ValueError):

        DeliveryConfig(
            email_recipient=address,
            authorized_email_recipient=address
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"queue_capacity": 0},
        {"queue_capacity": 1001},
        {"max_attempts": 0},
        {"max_attempts": 6},
        {"retry_delay_seconds": 0},
        {"retry_delay_seconds": float("inf")},
        {"shutdown_timeout_seconds": 0},
    ]
)
def test_invalid_delivery_limits(overrides):

    with pytest.raises(ValueError):
        make_config(**overrides)


def test_missing_channel_rejected():

    with pytest.raises(ValueError):

        AlertDeliveryService(
            config=make_config()
        )


def test_unauthorized_channel_rejected():

    channel = FakeChannel(
        destination="https://other.example.test/alerts"
    )

    with pytest.raises(ValueError):

        AlertDeliveryService(
            config=make_config(),
            channels=(channel,)
        )


def test_duplicate_channel_rejected():

    with pytest.raises(ValueError):

        AlertDeliveryService(
            config=make_config(),
            channels=(FakeChannel(), FakeChannel())
        )


def test_unvalidated_dictionary_rejected(services):

    service = start_service(
        services,
        DeliveryConfig()
    )

    with pytest.raises(ValueError):

        service.submit(
            make_alert().model_dump()
        )


def test_invalid_constructed_alert_rejected(services):

    service = start_service(
        services,
        DeliveryConfig()
    )

    values = make_alert().model_dump()

    values["schema_version"] = "2.0"

    invalid = Alert.model_construct(**values)

    with pytest.raises(ValueError):

        service.submit(invalid)


def test_successful_delivery(services):

    channel = FakeChannel()

    service = start_service(
        services,
        make_config(),
        channel
    )

    alert = make_alert()

    assert service.submit(alert) == {
        ChannelName.WEBHOOK: QueueStatus.QUEUED
    }

    wait_until(lambda: len(channel.calls) == 1)

    assert channel.calls == [alert.alert_id]


def test_transient_failure_retried(services):

    channel = FakeChannel(
        results=[
            DeliveryResult.TRANSIENT_FAILURE,
            DeliveryResult.TRANSIENT_FAILURE,
            DeliveryResult.DELIVERED,
        ]
    )

    service = start_service(
        services,
        make_config(),
        channel
    )

    alert = make_alert()

    service.submit(alert)

    wait_until(lambda: len(channel.calls) == 3)

    assert channel.calls == [
        alert.alert_id,
        alert.alert_id,
        alert.alert_id,
    ]


def test_retry_limit_enforced(services, caplog):

    caplog.set_level(logging.INFO)

    channel = FakeChannel(
        results=[
            DeliveryResult.TRANSIENT_FAILURE
        ] * 5
    )

    service = start_service(
        services,
        make_config(max_attempts=3),
        channel
    )

    service.submit(make_alert())

    wait_until(
        lambda: "RETRY_EXHAUSTED" in caplog.text
    )

    assert len(channel.calls) == 3


def test_permanent_failure_not_retried(
    services,
    caplog
):

    caplog.set_level(logging.INFO)

    channel = FakeChannel(
        results=[DeliveryResult.PERMANENT_FAILURE]
    )

    service = start_service(
        services,
        make_config(),
        channel
    )

    service.submit(make_alert())

    wait_until(
        lambda: "Undelivered alert" in caplog.text
    )

    assert len(channel.calls) == 1

    assert "PERMANENT_FAILURE" in caplog.text


def test_exception_does_not_expose_secret(
    services,
    caplog
):

    caplog.set_level(logging.INFO)

    channel = ExceptionChannel()

    service = start_service(
        services,
        make_config(),
        channel
    )

    service.submit(make_alert())

    wait_until(
        lambda: "Undelivered alert" in caplog.text
    )

    assert (
        "SYNTHETIC_CONFIDENTIAL_CREDENTIAL"
        not in caplog.text
    )


def test_bounded_queue_overflow(services, caplog):

    caplog.set_level(logging.INFO)

    channel = BlockingChannel()

    service = start_service(
        services,
        make_config(queue_capacity=1),
        channel
    )

    try:

        service.submit(make_alert())

        assert channel.entered.wait(timeout=2)

        assert service.submit(make_alert()) == {
            ChannelName.WEBHOOK: QueueStatus.QUEUED
        }

        overflow = make_alert()

        assert service.submit(overflow) == {
            ChannelName.WEBHOOK: QueueStatus.QUEUE_FULL
        }

        assert str(overflow.alert_id) in caplog.text

    finally:

        channel.release.set()


def test_channels_operate_independently(services):

    webhook = BlockingChannel()

    email = FakeChannel(
        name=ChannelName.EMAIL,
        destination=EMAIL_ADDRESS
    )

    config = make_config(
        email_recipient=EMAIL_ADDRESS,
        authorized_email_recipient=EMAIL_ADDRESS
    )

    service = start_service(
        services,
        config,
        webhook,
        email
    )

    try:

        alert = make_alert()

        result = service.submit(alert)

        assert result == {
            ChannelName.WEBHOOK: QueueStatus.QUEUED,
            ChannelName.EMAIL: QueueStatus.QUEUED,
        }

        assert webhook.entered.wait(timeout=2)

        wait_until(lambda: len(email.calls) == 1)

        assert email.calls == [alert.alert_id]

        assert not webhook.release.is_set()

    finally:

        webhook.release.set()


def test_pending_alert_reported_on_shutdown(
    caplog
):

    caplog.set_level(logging.INFO)

    channel = BlockingChannel()

    service = AlertDeliveryService(
        config=make_config(
            queue_capacity=1,
            shutdown_timeout_seconds=0.1
        ),
        channels=(channel,)
    )

    service.start()

    try:

        service.submit(make_alert())

        assert channel.entered.wait(timeout=2)

        pending = make_alert()

        service.submit(pending)

        service.stop()

        assert "UNDELIVERED_SHUTDOWN" in caplog.text

        assert str(pending.alert_id) in caplog.text

    finally:

        channel.release.set()
        service.stop()


def test_submission_before_start():

    service = AlertDeliveryService(
        config=make_config(),
        channels=(FakeChannel(),)
    )

    try:

        assert service.submit(make_alert()) == {
            ChannelName.WEBHOOK: QueueStatus.STOPPED
        }

    finally:

        service.stop()