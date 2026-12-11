from dataclasses import dataclass
from enum import Enum

import httpx


class HealthStatus(str, Enum):
    HEALTHY = "HEALTHY"
    UNHEALTHY = "UNHEALTHY"
    TIMEOUT = "TIMEOUT"
    UNREACHABLE = "UNREACHABLE"


@dataclass(frozen=True)
class HealthCheckResult:
    status: HealthStatus
    status_code: int | None = None


class HealthMonitor:

    def __init__(self, base_url: str):
        self.health_url = f"{base_url}/health"

    def check(self, client: httpx.Client) -> HealthCheckResult:

        try:
            with client.stream("GET", self.health_url) as response:

                if response.status_code == 200:
                    return HealthCheckResult(
                        status=HealthStatus.HEALTHY,
                        status_code=response.status_code
                    )

                return HealthCheckResult(
                    status=HealthStatus.UNHEALTHY,
                    status_code=response.status_code
                )

        except httpx.TimeoutException:
            return HealthCheckResult(
                status=HealthStatus.TIMEOUT
            )

        except httpx.RequestError:
            return HealthCheckResult(
                status=HealthStatus.UNREACHABLE
            )