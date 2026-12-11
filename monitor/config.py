import os
import math
from dataclasses import dataclass
from urllib.parse import urlsplit

from alert_types import ServiceId


def read_positive_number(name: str, default: str) -> float:

    value = float(os.getenv(name, default))

    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number.")

    return value


@dataclass(frozen=True)
class MonitorConfig:
    service_id: str
    base_url: str
    interval_seconds: float
    timeout_seconds: float

    @classmethod
    def from_env(cls):

        base_url = os.getenv(
            "VLLM_BASE_URL",
            "http://mock-vllm:8000"
        ).rstrip("/")

        parsed_url = urlsplit(base_url)

        if (
            parsed_url.scheme not in ("http", "https")
            or not parsed_url.hostname
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise ValueError("Invalid VLLM_BASE_URL configuration.")

        service_id = ServiceId(
            os.getenv(
                "MONITORED_SERVICE_ID",
                "mock-vllm"
            )
        )

        return cls(
            service_id=service_id.value,
            base_url=base_url,
            interval_seconds=read_positive_number(
                "MONITOR_INTERVAL_SECONDS", "5"
            ),
            timeout_seconds=read_positive_number(
                "HTTP_TIMEOUT_SECONDS", "3"
            )
        )