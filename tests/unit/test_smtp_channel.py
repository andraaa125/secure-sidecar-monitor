import json
import ssl
import smtplib

from unittest.mock import Mock

import pytest

import smtp_channel

from smtp_channel import (
    EmailChannel,
    read_password_file,
)

from alert_delivery import DeliveryResult
from alert_model import Alert

from alert_types import (
    FailureType,
    Severity,
    DetectionSource,
)

from failure_detector import FailureEvent


SENDER = "sender@example.test"
RECIPIENT = "recipient@example.test"

TEST_PASSWORD = "abcdefghijklmnop"


@pytest.fixture
def password_file(tmp_path):

    path = tmp_path / "smtp-password"

    path.write_text(
        TEST_PASSWORD,
        encoding="ascii"
    )

    return path


@pytest.fixture
def channel(password_file):

    return EmailChannel(
        sender=SENDER,
        recipient=RECIPIENT,
        password_file=str(password_file)
    )


@pytest.fixture
def alert():

    return Alert.from_failure(
        "mock-vllm",
        FailureEvent(
            failure_type=FailureType.GPU_OOM,
            severity=Severity.CRITICAL,
            detection_source=DetectionSource.APPLICATION_LOG
        )
    )


@pytest.fixture
def smtp_mock(monkeypatch):

    connection = Mock()

    connection.send_message.return_value = {}

    factory = Mock(return_value=connection)

    monkeypatch.setattr(
        smtp_channel.smtplib,
        "SMTP_SSL",
        factory
    )

    return factory, connection


def test_reads_password(password_file):

    assert read_password_file(
        str(password_file)
    ) == TEST_PASSWORD


def test_missing_password_rejected(tmp_path):

    with pytest.raises(ValueError):

        read_password_file(
            str(tmp_path / "missing")
        )


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"short",
        b"a" * 129,
        b"\xff" * 16,
    ]
)
def test_invalid_password_rejected(
    tmp_path,
    content
):

    path = tmp_path / "credential"

    path.write_bytes(content)

    with pytest.raises(ValueError):

        read_password_file(str(path))


def test_tls_certificate_validation(channel):

    context = channel._tls_context

    assert context.verify_mode == ssl.CERT_REQUIRED

    assert context.check_hostname is True

    assert (
        context.minimum_version
        >= ssl.TLSVersion.TLSv1_2
    )


def test_email_contains_only_structured_alert(
    channel,
    alert
):

    message = channel.build_message(alert)

    payload = json.loads(
        message.get_content()
    )

    assert payload == alert.model_dump(
        mode="json"
    )

    assert len(payload) == 7

    assert str(message["From"]) == SENDER

    assert str(message["To"]) == RECIPIENT

    assert message["Cc"] is None

    assert message["Bcc"] is None

    assert TEST_PASSWORD not in message.as_string()


def test_stable_message_id(channel, alert):

    first = channel.build_message(alert)

    second = channel.build_message(alert)

    assert first["Message-ID"] == second["Message-ID"]

    assert str(alert.alert_id) in first["Message-ID"]


def test_authenticated_tls_delivery(
    channel,
    alert,
    smtp_mock
):

    factory, connection = smtp_mock

    result = channel.send(alert)

    assert result == DeliveryResult.DELIVERED

    factory.assert_called_once_with(
        host="smtp.gmail.com",
        port=465,
        timeout=8.0,
        context=channel._tls_context
    )

    connection.login.assert_called_once_with(
        SENDER,
        TEST_PASSWORD
    )

    arguments = (
        connection.send_message.call_args.kwargs
    )

    assert arguments["from_addr"] == SENDER

    assert arguments["to_addrs"] == [RECIPIENT]

    connection.close.assert_called_once()


def test_invalid_alert_is_not_sent(
    channel,
    alert,
    smtp_mock
):

    factory, _ = smtp_mock

    values = alert.model_dump()

    values["schema_version"] = "2.0"

    invalid = Alert.model_construct(**values)

    assert channel.send(invalid) == (
        DeliveryResult.PERMANENT_FAILURE
    )

    factory.assert_not_called()


@pytest.mark.parametrize(
    "error, expected",
    [
        (
            smtplib.SMTPAuthenticationError(
                535, b"Authentication failed"
            ),
            DeliveryResult.PERMANENT_FAILURE
        ),
        (
            smtplib.SMTPAuthenticationError(
                454, b"Temporary failure"
            ),
            DeliveryResult.TRANSIENT_FAILURE
        ),
        (
            smtplib.SMTPDataError(
                451, b"Temporary failure"
            ),
            DeliveryResult.TRANSIENT_FAILURE
        ),
        (
            smtplib.SMTPDataError(
                554, b"Rejected"
            ),
            DeliveryResult.PERMANENT_FAILURE
        ),
        (
            smtplib.SMTPServerDisconnected(),
            DeliveryResult.TRANSIENT_FAILURE
        ),
        (
            TimeoutError(),
            DeliveryResult.TRANSIENT_FAILURE
        ),
        (
            ssl.SSLCertVerificationError(),
            DeliveryResult.PERMANENT_FAILURE
        ),
    ]
)
def test_delivery_failure_classification(
    channel,
    alert,
    smtp_mock,
    error,
    expected
):

    _, connection = smtp_mock

    connection.login.side_effect = error

    assert channel.send(alert) == expected

    connection.close.assert_called_once()


@pytest.mark.parametrize(
    "code, expected",
    [
        (450, DeliveryResult.TRANSIENT_FAILURE),
        (550, DeliveryResult.PERMANENT_FAILURE),
    ]
)
def test_recipient_rejection(
    channel,
    alert,
    smtp_mock,
    code,
    expected
):

    _, connection = smtp_mock

    connection.send_message.side_effect = (
        smtplib.SMTPRecipientsRefused(
            {
                RECIPIENT: (
                    code,
                    b"Recipient rejected"
                )
            }
        )
    )

    assert channel.send(alert) == expected


def test_untrusted_certificate_prevents_login(
    channel,
    alert,
    smtp_mock
):

    factory, connection = smtp_mock

    factory.side_effect = (
        ssl.SSLCertVerificationError()
    )

    assert channel.send(alert) == (
        DeliveryResult.PERMANENT_FAILURE
    )

    connection.login.assert_not_called()

    connection.send_message.assert_not_called()