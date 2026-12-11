import os
import time
import logging

import httpx


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("sidecar-monitor")

VLLM_BASE_URL = os.getenv(
    "VLLM_BASE_URL",
    "http://mock-vllm:8000"
)

MONITOR_INTERVAL = 5
HTTP_TIMEOUT = 3


def main():
    logger.info("Sidecar monitor started.")

    with httpx.Client(timeout=HTTP_TIMEOUT) as client:
        while True:
            try:
                response = client.get(
                    f"{VLLM_BASE_URL}/health"
                )

                logger.info(
                    "Health endpoint returned HTTP %s",
                    response.status_code
                )

            except httpx.RequestError:
                logger.warning(
                    "Unable to reach the monitored service."
                )

            time.sleep(MONITOR_INTERVAL)


if __name__ == "__main__":
    main()