import os
import math
import re
import ssl
import smtplib

from pathlib import Path
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime

from alert_model import Alert

from alert_delivery import DeliveryResult

from delivery_config import (
    ChannelName,
    validate_email_address,
)


SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465


def read_password_file(path: str) -> str:

    try:

        with Path(path).open("rb") as file:

            content = file.read(129)

        if len(content) > 128:

            raise ValueError("Invalid SMTP credential.")

        password = content.decode("ascii").strip()

    except (OSError, UnicodeError):

        raise ValueError(
            "SMTP credential unavailable."
        ) from None

    if re.fullmatch(r"[A-Za-z0-9]{16}", password) is None:

        raise ValueError("Invalid SMTP credential.")

    return password


def classify_response(code: int) -> DeliveryResult:

    if 400 <= code < 500:

        return DeliveryResult.TRANSIENT_FAILURE

    return DeliveryResult.PERMANENT_FAILURE


class EmailChannel:

    name = ChannelName.EMAIL

    def __init__(
        self,
        sender: str,
        recipient: str,
        password_file: str,
        timeout_seconds: float = 8.0
    ):

        validate_email_address(sender)
        validate_email_address(recipient)

        if (
            not math.isfinite(timeout_seconds)
            or not 1 <= timeout_seconds <= 30
        ):

            raise ValueError("Invalid SMTP timeout.")

        self.sender = sender
        self.destination = recipient
        self.timeout_seconds = timeout_seconds

        self._password = read_password_file(
            password_file
        )

        self._tls_context = ssl.create_default_context()

        self._tls_context.minimum_version = (
            ssl.TLSVersion.TLSv1_2
        )

    @classmethod
    def from_env(cls, recipient: str):

        return cls(

            sender=os.getenv(
                "ALERT_SMTP_USERNAME",
                ""
            ),

            recipient=recipient,

            password_file=os.getenv(
                "ALERT_SMTP_PASSWORD_FILE",
                "/run/secrets/smtp-password"
            ),

            timeout_seconds=float(
                os.getenv(
                    "ALERT_SMTP_TIMEOUT_SECONDS",
                    "8"
                )
            )
        )

    def build_message(self, alert: Alert):

        if type(alert) is not Alert:

            raise ValueError("Invalid alert.")

        values = {
            field: getattr(alert, field)
            for field in Alert.model_fields
        }

        validated = Alert.model_validate(
            values,
            strict=True
        )

        message = EmailMessage(policy=SMTP)

        message["From"] = self.sender
        message["To"] = self.destination

        message["Subject"] = (
            f"Secure Sidecar Monitor: "
            f"{validated.failure_type.value}"
        )

        message["Date"] = format_datetime(
            validated.timestamp
        )

        message["Message-ID"] = (
            f"<{validated.alert_id}"
            "@secure-sidecar-monitor.local>"
        )

        message.set_content(
            validated.to_json(),
            subtype="plain",
            charset="utf-8"
        )

        return message

    def send(self, alert: Alert) -> DeliveryResult:

        try:

            message = self.build_message(alert)

        except (ValueError, TypeError, AttributeError):

            return DeliveryResult.PERMANENT_FAILURE

        connection = None

        try:

            connection = smtplib.SMTP_SSL(
                host=SMTP_HOST,
                port=SMTP_PORT,
                timeout=self.timeout_seconds,
                context=self._tls_context
            )

            connection.login(
                self.sender,
                self._password
            )

            refused = connection.send_message(
                message,
                from_addr=self.sender,
                to_addrs=[self.destination]
            )

            if refused:

                response = refused.get(
                    self.destination
                )

                if response is None:

                    return DeliveryResult.PERMANENT_FAILURE

                return classify_response(response[0])

            return DeliveryResult.DELIVERED

        except smtplib.SMTPRecipientsRefused as error:

            response = error.recipients.get(
                self.destination
            )

            if response is None:

                return DeliveryResult.PERMANENT_FAILURE

            return classify_response(response[0])

        except ssl.SSLError:

            return DeliveryResult.PERMANENT_FAILURE

        except smtplib.SMTPResponseException as error:

            return classify_response(error.smtp_code)

        except (
            smtplib.SMTPServerDisconnected,
            TimeoutError,
            ConnectionError,
            OSError
        ):

            return DeliveryResult.TRANSIENT_FAILURE

        except smtplib.SMTPException:

            return DeliveryResult.PERMANENT_FAILURE

        finally:

            if connection is not None:

                try:

                    connection.close()

                except OSError:

                    pass