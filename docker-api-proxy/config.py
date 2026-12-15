import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ProxyConfig:
    container_name: str
    docker_timeout: int = 5
    log_tail: int = 100
    event_window_seconds: int = 60
    max_log_bytes: int = 65536
    max_events: int = 200

    @classmethod
    def from_env(cls):
        container_name = os.getenv(
            "MONITORED_CONTAINER_NAME",
            "mock-vllm"
        )

        if container_name != "mock-vllm":
            raise ValueError(
                "Container is not authorized for monitoring."
            )

        return cls(container_name=container_name)