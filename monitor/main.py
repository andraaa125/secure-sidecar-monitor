import logging
import signal
import time
from threading import Event

import httpx

from config import MonitorConfig


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("sidecar-monitor")

# Avoid unnecessary HTTP request details in application logs.
logging.getLogger("httpx").setLevel(logging.WARNING)


class SidecarMonitor:

    def __init__(self, config: MonitorConfig):
        self.config = config
        self.stop_event = Event()

    def stop(self):
        self.stop_event.set()

    def monitor_once(self, client: httpx.Client):
        response = client.get(
            f"{self.config.base_url}/health"
        )

        logger.info(
            "Health endpoint returned HTTP %s",
            response.status_code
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

                except httpx.TimeoutException:
                    logger.warning(
                        "Monitoring request timed out."
                    )

                except httpx.RequestError:
                    logger.warning(
                        "Unable to reach the monitored service."
                    )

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