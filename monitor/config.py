import os
import math
from dataclasses import dataclass
from urllib.parse import urlsplit

from alert_types import ServiceId


def read_positive_number(name: str, default: str) -> float:

    value = float(os.getenv(name, default))

    if not math.isfinite(value) or value <= 0:
        raise ValueError(
            f"{name} must be a positive finite number."
        )

    return value


def read_boolean(name: str, default: str) -> bool:

    value = os.getenv(
        name,
        default
    ).strip().lower()

    if value not in {"true", "false"}:
        raise ValueError(
            f"{name} must be true or false."
        )

    return value == "true"


def read_base_url(name: str, default: str) -> str:

    base_url = os.getenv(name, default).rstrip("/")

    parsed_url = urlsplit(base_url)

    if (
        parsed_url.scheme not in ("http", "https")
        or not parsed_url.hostname
        or parsed_url.username is not None
        or parsed_url.password is not None
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise ValueError(
            f"Invalid {name} configuration."
        )

    return base_url


@dataclass(frozen=True)
class MonitorConfig:

    service_id: str
    base_url: str
    interval_seconds: float
    timeout_seconds: float

    docker_proxy_url: str = (
        "http://docker-api-proxy:8080"
    )

    docker_timeout_seconds: float = 6.0
    simulated_host_oom_enabled: bool = False
    stall_threshold_seconds: float = 30.0

    @classmethod
    def from_env(cls):

        base_url = read_base_url(
            "VLLM_BASE_URL",
            "http://mock-vllm:8000"
        )

        docker_proxy_url = read_base_url(
            "DOCKER_PROXY_URL",
            "http://docker-api-proxy:8080"
        )

        if docker_proxy_url != (
            "http://docker-api-proxy:8080"
        ):
            raise ValueError(
                "Unauthorized Docker proxy URL."
            )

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
            ),

            docker_proxy_url=docker_proxy_url,

            docker_timeout_seconds=read_positive_number(
                "DOCKER_TIMEOUT_SECONDS", "6"
            ),

            simulated_host_oom_enabled=read_boolean(
                "ENABLE_SIMULATED_HOST_OOM",
                "false"
            ),

            stall_threshold_seconds=read_positive_number(
                "STALL_THRESHOLD_SECONDS",
                "30"
            )
        )