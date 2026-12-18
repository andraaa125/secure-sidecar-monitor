import os
import math
import re
import ipaddress

from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlsplit

from config import read_boolean, read_positive_number


class ChannelName(str, Enum):
    WEBHOOK = "webhook"
    EMAIL = "email"


def valid_hostname(hostname: str) -> bool:

    if not hostname or "%" in hostname:
        return False

    try:

        ipaddress.ip_address(hostname)

        return True

    except ValueError:
        pass

    if len(hostname) > 253:
        return False

    return all(
        re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?",
            label
        ) is not None
        for label in hostname.split(".")
    )


def validate_webhook_url(value: str):

    if (
        not isinstance(value, str)
        or not value
        or len(value) > 2048
        or not value.isascii()
        or any(ord(char) <= 32 or ord(char) == 127 for char in value)
        or "\\" in value
        or "?" in value
        or "#" in value
    ):

        raise ValueError("Invalid webhook destination.")

    try:

        parsed = urlsplit(value)

        port = parsed.port

    except ValueError:

        raise ValueError(
            "Invalid webhook destination."
        ) from None

    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not valid_hostname(parsed.hostname)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.netloc.endswith(":")
        or (port is not None and not 1 <= port <= 65535)
    ):

        raise ValueError(
            "Webhook requires a valid HTTPS destination."
        )


def validate_email_address(value: str):

    if (
        not isinstance(value, str)
        or not value.isascii()
        or len(value) > 254
        or value.count("@") != 1
    ):

        raise ValueError("Invalid email destination.")

    local, domain = value.split("@")

    atom = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"

    if (
        not local
        or len(local) > 64
        or re.fullmatch(
            rf"{atom}(?:\.{atom})*",
            local
        ) is None
        or "." not in domain
        or not valid_hostname(domain)
    ):

        raise ValueError("Invalid email destination.")


@dataclass(frozen=True)
class DeliveryConfig:

    webhook_url: str | None = None
    authorized_webhook_url: str | None = None

    email_recipient: str | None = None
    authorized_email_recipient: str | None = None

    queue_capacity: int = 100
    max_attempts: int = 3
    retry_delay_seconds: float = 1.0
    shutdown_timeout_seconds: float = 10.0

    def __post_init__(self):

        if (
            type(self.queue_capacity) is not int
            or not 1 <= self.queue_capacity <= 1000
        ):

            raise ValueError("Invalid alert queue capacity.")

        if (
            type(self.max_attempts) is not int
            or not 1 <= self.max_attempts <= 5
        ):

            raise ValueError("Invalid delivery retry limit.")

        if (
            not math.isfinite(self.retry_delay_seconds)
            or not 0 < self.retry_delay_seconds <= 5
        ):

            raise ValueError("Invalid retry delay.")

        if (
            not math.isfinite(self.shutdown_timeout_seconds)
            or not 0 < self.shutdown_timeout_seconds <= 30
        ):

            raise ValueError("Invalid delivery shutdown timeout.")

        if self.webhook_url is not None:

            validate_webhook_url(self.webhook_url)

            validate_webhook_url(
                self.authorized_webhook_url
            )

            if self.webhook_url != self.authorized_webhook_url:

                raise ValueError(
                    "Webhook destination is not authorized."
                )

        elif self.authorized_webhook_url is not None:

            raise ValueError(
                "Invalid disabled webhook configuration."
            )

        if self.email_recipient is not None:

            validate_email_address(self.email_recipient)

            validate_email_address(
                self.authorized_email_recipient
            )

            if (
                self.email_recipient
                != self.authorized_email_recipient
            ):

                raise ValueError(
                    "Email destination is not authorized."
                )

        elif self.authorized_email_recipient is not None:

            raise ValueError(
                "Invalid disabled email configuration."
            )

    def enabled_destinations(self):

        destinations = {}

        if self.webhook_url is not None:

            destinations[ChannelName.WEBHOOK] = (
                self.webhook_url
            )

        if self.email_recipient is not None:

            destinations[ChannelName.EMAIL] = (
                self.email_recipient
            )

        return destinations

    @classmethod
    def from_env(cls):

        webhook_enabled = read_boolean(
            "ALERT_WEBHOOK_ENABLED",
            "false"
        )

        email_enabled = read_boolean(
            "ALERT_EMAIL_ENABLED",
            "false"
        )

        return cls(
            webhook_url=(
                os.getenv("ALERT_WEBHOOK_URL", "")
                if webhook_enabled else None
            ),

            authorized_webhook_url=(
                os.getenv("ALERT_AUTHORIZED_WEBHOOK_URL", "")
                if webhook_enabled else None
            ),

            email_recipient=(
                os.getenv("ALERT_EMAIL_RECIPIENT", "")
                if email_enabled else None
            ),

            authorized_email_recipient=(
                os.getenv(
                    "ALERT_AUTHORIZED_EMAIL_RECIPIENT",
                    ""
                )
                if email_enabled else None
            ),

            queue_capacity=int(
                os.getenv("ALERT_QUEUE_CAPACITY", "100")
            ),

            max_attempts=int(
                os.getenv("ALERT_MAX_ATTEMPTS", "3")
            ),

            retry_delay_seconds=read_positive_number(
                "ALERT_RETRY_DELAY_SECONDS",
                "1"
            ),

            shutdown_timeout_seconds=read_positive_number(
                "ALERT_SHUTDOWN_TIMEOUT_SECONDS",
                "10"
            )
        )