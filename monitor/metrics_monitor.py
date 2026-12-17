import math
import time
from dataclasses import dataclass
from enum import Enum

import httpx
from prometheus_client.parser import text_string_to_metric_families


class MetricsStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    MISSING = "MISSING"
    MALFORMED = "MALFORMED"
    TOO_LARGE = "TOO_LARGE"
    HTTP_ERROR = "HTTP_ERROR"
    TIMEOUT = "TIMEOUT"
    UNREACHABLE = "UNREACHABLE"


@dataclass(frozen=True)
class MetricsSnapshot:
    requests_running: float
    requests_waiting: float
    generation_tokens_total: float
    request_success_total: float
    sampled_at: float


@dataclass(frozen=True)
class MetricsResult:
    status: MetricsStatus
    snapshot: MetricsSnapshot | None = None
    counter_reset: bool = False
    comparable: bool = False


class MissingMetricsError(ValueError):
    pass


class MetricsMonitor:

    MAX_RESPONSE_BYTES = 1_048_576
    MAX_SERIES = 4096

    REQUIRED_METRICS = {
        "vllm:num_requests_running": "gauge",
        "vllm:num_requests_waiting": "gauge",
        "vllm:generation_tokens_total": "counter",
        "vllm:request_success_total": "counter"
    }

    def __init__(self, base_url: str):
        self.metrics_url = f"{base_url}/metrics"
        self.previous_series = None

    def invalid_result(self, status: MetricsStatus):
        # Do not compare samples across a failed collection.
        self.previous_series = None

        return MetricsResult(status=status)

    def parse_metrics(self, content: str):

        series = {
            name: {}
            for name in self.REQUIRED_METRICS
        }

        series_count = 0

        for family in text_string_to_metric_families(content):

            for sample in family.samples:

                if sample.name not in self.REQUIRED_METRICS:
                    continue

                expected_type = self.REQUIRED_METRICS[sample.name]

                if family.type not in {
                    expected_type,
                    "unknown",
                    "untyped"
                }:
                    raise ValueError("Unexpected metric type.")

                value = float(sample.value)

                if not math.isfinite(value) or value < 0:
                    raise ValueError("Invalid metric value.")

                labels = tuple(sorted(sample.labels.items()))

                metric_series = series[sample.name]

                if labels in metric_series:
                    raise ValueError("Duplicate metric series.")

                metric_series[labels] = value

                series_count += 1

                if series_count > self.MAX_SERIES:
                    raise ValueError("Too many metric series.")

        if any(not values for values in series.values()):
            raise MissingMetricsError("Required metrics are missing.")

        totals = {
            name: math.fsum(values.values())
            for name, values in series.items()
        }

        if any(
            not math.isfinite(value)
            for value in totals.values()
        ):
            raise ValueError("Invalid metric total.")

        snapshot = MetricsSnapshot(
            requests_running=totals[
                "vllm:num_requests_running"
            ],
            requests_waiting=totals[
                "vllm:num_requests_waiting"
            ],
            generation_tokens_total=totals[
                "vllm:generation_tokens_total"
            ],
            request_success_total=totals[
                "vllm:request_success_total"
            ],
            sampled_at=time.monotonic()
        )

        return snapshot, series

    def process_metrics(self, snapshot, series):

        counter_reset = False
        comparable = False

        previous = self.previous_series

        if previous is not None:

            same_series = all(
                previous[name].keys() == series[name].keys()
                for name in self.REQUIRED_METRICS
            )

            for name, metric_type in self.REQUIRED_METRICS.items():

                if metric_type != "counter":
                    continue

                shared_labels = (
                    previous[name].keys()
                    & series[name].keys()
                )

                for labels in shared_labels:

                    if series[name][labels] < previous[name][labels]:
                        counter_reset = True

            comparable = same_series and not counter_reset

        self.previous_series = series

        return MetricsResult(
            status=MetricsStatus.AVAILABLE,
            snapshot=snapshot,
            counter_reset=counter_reset,
            comparable=comparable
        )

    def collect(self, client: httpx.Client) -> MetricsResult:

        try:
            with client.stream(
                "GET",
                self.metrics_url,
                headers={
                    "Accept": "text/plain; version=0.0.4",
                    "Accept-Encoding": "identity"
                },
                follow_redirects=False
            ) as response:

                if response.status_code != 200:
                    return self.invalid_result(
                        MetricsStatus.HTTP_ERROR
                    )

                encoding = response.headers.get(
                    "Content-Encoding",
                    "identity"
                ).strip().lower()

                if encoding != "identity":
                    return self.invalid_result(
                        MetricsStatus.MALFORMED
                    )

                content = bytearray()

                for chunk in response.iter_bytes(
                    chunk_size=8192
                ):

                    if (
                        len(content) + len(chunk)
                        > self.MAX_RESPONSE_BYTES
                    ):
                        return self.invalid_result(
                            MetricsStatus.TOO_LARGE
                        )

                    content.extend(chunk)

            snapshot, series = self.parse_metrics(
                content.decode("utf-8")
            )

            return self.process_metrics(snapshot, series)

        except MissingMetricsError:
            return self.invalid_result(
                MetricsStatus.MISSING
            )

        except httpx.TimeoutException:
            return self.invalid_result(
                MetricsStatus.TIMEOUT
            )

        except httpx.RequestError:
            return self.invalid_result(
                MetricsStatus.UNREACHABLE
            )

        except (ValueError, OverflowError):
            return self.invalid_result(
                MetricsStatus.MALFORMED
            )