import logging
import signal
import time
from threading import Event

import httpx

from config import MonitorConfig
from health_monitor import HealthMonitor, HealthStatus
from failure_detector import FailureDetector
from alert_model import Alert


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("sidecar-monitor")

logging.getLogger("httpx").setLevel(logging.WARNING)


class SidecarMonitor:

    def __init__(self, config: MonitorConfig):
        self.config = config
        self.stop_event = Event()

        self.health_monitor = HealthMonitor(
            config.base_url
        )

        self.failure_detector = FailureDetector()

    def stop(self):
        self.stop_event.set()

    def monitor_once(self, client: httpx.Client):

        result = self.health_monitor.check(client)

        previous_failure = self.failure_detector.active_failure

        if result.status == HealthStatus.HEALTHY:
            logger.info(
                "Health status: %s | HTTP %s",
                result.status.value,
                result.status_code
            )

        elif result.status == HealthStatus.UNHEALTHY:
            logger.warning(
                "Health status: %s | HTTP %s",
                result.status.value,
                result.status_code
            )

        else:
            logger.warning(
                "Health status: %s",
                result.status.value
            )

        # Classify the observed health status.
        failure = self.failure_detector.detect(result)

        # Report recovery from an active failure.
        if (
            previous_failure is not None
            and result.status == HealthStatus.HEALTHY
        ):
            logger.info("Service recovered.")

        # Generate an alert for a new failure.
        if failure is not None:

            alert = Alert.from_failure(
                service_id=self.config.service_id,
                failure=failure
            )

            logger.warning(
                "Failure detected: %s",
                failure.failure_type.value
            )

            logger.info(
                "Structured alert: %s",
                alert.to_json()
            )

    def run(self):
        logger.info("Sidecar monitor started.")

        logger.info(
            "Monitoring interval: %s seconds",
            self.config.interval_seconds
        )

        logger.info(
            "HTTP timeout: %s seconds",
            self.config.timeout_seconds
        )

        with httpx.Client(
            timeout=self.config.timeout_seconds,
            follow_redirects=False,
            trust_env=False
        ) as client:

            while not self.stop_event.is_set():
                started_at = time.monotonic()

                try:
                    self.monitor_once(client)

                except Exception:
                    logger.error(
                        "Unexpected monitoring error."
                    )

                elapsed = time.monotonic() - started_at

                remaining = max(
                    0,
                    self.config.interval_seconds - elapsed
                )

                self.stop_event.wait(remaining)

        logger.info("Sidecar monitor stopped.")


def main():

    try:
        config = MonitorConfig.from_env()

    except ValueError:
        logger.error("Invalid monitor configuration.")
        return 1

    monitor = SidecarMonitor(config)

    def handle_shutdown(signum, frame):
        monitor.stop()

    signal.signal(signal.SIGTERM, handle_shutdown)
    signal.signal(signal.SIGINT, handle_shutdown)

    monitor.run()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())