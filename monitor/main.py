import logging
import signal
import time

from threading import Event, Thread

import httpx

from config import MonitorConfig
from health_monitor import HealthMonitor, HealthStatus
from failure_detector import FailureDetector, FailureEvent
from alert_model import Alert
from docker_monitor import DockerMonitor
from docker_models import DockerStatus, ContainerStatus
from crash_detector import CrashDetector
from restart_detector import RestartDetector
from oom_detector import OOMDetector
from gpu_detector import GPUErrorDetector
from metrics_monitor import MetricsMonitor, MetricsStatus
from stall_detector import SilentStallDetector
from failure_correlator import FailureCorrelator
from delivery_config import DeliveryConfig
from alert_delivery import AlertDeliveryService
from smtp_channel import EmailChannel


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("sidecar-monitor")

logging.getLogger("httpx").setLevel(logging.WARNING)


class SidecarMonitor:

    def __init__(
        self,
        config: MonitorConfig,
        delivery_service: AlertDeliveryService | None = None
    ):

        self.config = config
        self.stop_event = Event()

        self.delivery_service = (
            delivery_service
            if delivery_service is not None
            else AlertDeliveryService(DeliveryConfig())
        )

        self.health_monitor = HealthMonitor(
            config.base_url
        )

        self.failure_detector = FailureDetector()

        self.docker_monitor = DockerMonitor(
            config.docker_proxy_url
        )

        self.crash_detector = CrashDetector(
            settlement_seconds=10.0
        )

        self.restart_detector = RestartDetector(
            settlement_seconds=10.0
        )

        self.oom_detector = OOMDetector(
            settlement_seconds=10.0,
            enable_simulated_host_oom=(
                config.simulated_host_oom_enabled
            )
        )

        self.gpu_detector = GPUErrorDetector()

        self.metrics_monitor = MetricsMonitor(
            config.base_url
        )

        self.stall_detector = SilentStallDetector(
            threshold_seconds=(
                config.stall_threshold_seconds
            ),
            max_sample_gap_seconds=(
                config.interval_seconds * 2
                + config.timeout_seconds
            )
        )

        self.failure_correlator = FailureCorrelator(
            wait_seconds=(
                10 + config.interval_seconds * 2
            ),
            evidence_window_seconds=(
                config.interval_seconds + config.timeout_seconds
            )
        )

        self.latest_lifecycle = None
        self.latest_metrics = None

        self.latest_health_observation = None
        self.latest_lifecycle_observation = None

        self.previous_state_status = None
        self.previous_events_status = None
        self.previous_logs_status = None
        self.previous_metrics_status = None

        self.previous_container_state = None

    def stop(self):

        self.stop_event.set()

    def emit_alert(self, failure: FailureEvent):

        outcomes = self.failure_correlator.process_specific(
            failure
        )

        for outcome in outcomes:
            self.publish_alert(outcome)

    def publish_alert(self, failure: FailureEvent):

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

        try:

            self.delivery_service.submit(alert)

        except Exception:

            logger.error(
                "Alert delivery submission failed."
            )

    def monitor_once(self, client: httpx.Client):

        result = self.health_monitor.check(client)

        self.latest_health_observation = (
            result.status,
            time.monotonic()
        )

        previous_failure = (
            self.failure_detector.active_failure
        )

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

        failure = self.failure_detector.detect(result)

        outcomes = self.failure_correlator.process_health(
            status=result.status,
            failure=failure,
            scope=self.get_health_correlation_scope()
        )

        for outcome in outcomes:
            self.publish_alert(outcome)

        if (
            previous_failure is not None
            and result.status == HealthStatus.HEALTHY
        ):
            logger.info("Service recovered.")

    def get_health_correlation_scope(self):

        observation = self.latest_lifecycle_observation

        if observation is None:
            return None

        lifecycle, observed_at = observation

        max_age = (
            self.config.interval_seconds * 2
            + self.config.docker_timeout_seconds * 2
        )

        if time.monotonic() - observed_at > max_age:
            return None

        if lifecycle.state_status != DockerStatus.AVAILABLE:
            return None

        state = lifecycle.state

        if state is None:
            return None

        started_ns = self.crash_detector.parse_timestamp(
            state.started_at
        )

        if started_ns is None or started_ns <= 0:
            return None

        return (state.container_id, started_ns)

    def monitor_docker_once(
        self,
        client: httpx.Client
    ):

        result = self.docker_monitor.collect(client)

        self.latest_lifecycle = result

        self.latest_lifecycle_observation = (
            result,
            time.monotonic()
        )

        if (
            result.state_status
            != self.previous_state_status
        ):

            if result.state_status == DockerStatus.AVAILABLE:

                logger.info(
                    "Docker state API: AVAILABLE"
                )

            else:

                logger.warning(
                    "Docker state API: %s",
                    result.state_status.value
                )

            self.previous_state_status = (
                result.state_status
            )

        if (
            result.events_status
            != self.previous_events_status
        ):

            if result.events_status == DockerStatus.AVAILABLE:

                logger.info(
                    "Docker events API: AVAILABLE"
                )

            else:

                logger.warning(
                    "Docker events API: %s",
                    result.events_status.value
                )

            self.previous_events_status = (
                result.events_status
            )

        state = result.state

        if state is not None:

            if state != self.previous_container_state:

                logger.info(
                    "Container state: %s | "
                    "Running: %s | "
                    "Exit code: %s | "
                    "OOM killed: %s | "
                    "Restart count: %s",
                    state.status.value,
                    state.running,
                    state.exit_code,
                    state.oom_killed,
                    state.restart_count
                )

                self.previous_container_state = state

        else:

            self.previous_container_state = None

        for event in result.events:

            logger.info(
                "Docker lifecycle event: %s | "
                "Container ID: %s",
                event.action.value,
                event.container_id[:12]
            )

        # Detect container OOM events.
        oom_failures = self.oom_detector.detect_container(
            result
        )

        for failure in oom_failures:
            self.emit_alert(failure)

        # Evaluate container termination evidence.
        terminations = self.crash_detector.detect(
            result
        )

        for termination in terminations:

            logger.info(
                "Termination classification: %s | "
                "Exit code: %s",
                termination.classification.value,
                termination.exit_code
            )

            if termination.failure is not None:
                self.emit_alert(termination.failure)

        # Detect restart and recreation events.
        lifecycle_changes = self.restart_detector.detect(
            result
        )

        for change in lifecycle_changes:

            logger.warning(
                "Container lifecycle change: %s",
                change.classification.value
            )

            self.emit_alert(change.failure)

        # Read logs only when the container identity is available.
        if (
            result.state_status == DockerStatus.AVAILABLE
            and state is not None
        ):

            self.monitor_logs_once(
                client,
                state.container_id
            )

    def monitor_logs_once(
        self,
        client: httpx.Client,
        expected_container_id: str
    ):

        status, container_logs = (
            self.docker_monitor.get_logs(client)
        )

        if status != self.previous_logs_status:

            if status == DockerStatus.AVAILABLE:

                logger.info(
                    "Docker logs API: AVAILABLE"
                )

            else:

                logger.warning(
                    "Docker logs API: %s",
                    status.value
                )

            self.previous_logs_status = status

        if (
            status != DockerStatus.AVAILABLE
            or container_logs is None
        ):
            return

        # Reject logs if the observed container identity has changed.
        if (
            container_logs.container_id
            != expected_container_id
        ):

            logger.warning(
                "Docker logs container identity mismatch."
            )

            return

        # Detect GPU memory and CUDA errors.
        gpu_failures = self.gpu_detector.detect(
            container_logs,
            expected_container_id
        )

        for failure in gpu_failures:
            self.emit_alert(failure)

        # Detect synthetic host OOM signals only when enabled.
        if self.config.simulated_host_oom_enabled:

            host_failures = self.oom_detector.detect_host(
                container_logs
            )

            for failure in host_failures:
                self.emit_alert(failure)

    def get_stall_context(self):

        now = time.monotonic()

        health_observation = (
            self.latest_health_observation
        )

        lifecycle_observation = (
            self.latest_lifecycle_observation
        )

        if (
            health_observation is None
            or lifecycle_observation is None
        ):
            return False, None

        health_status, health_timestamp = (
            health_observation
        )

        lifecycle, lifecycle_timestamp = (
            lifecycle_observation
        )

        health_max_age = (
            self.config.interval_seconds * 2
            + self.config.timeout_seconds
        )

        lifecycle_max_age = (
            self.config.interval_seconds * 2
            + self.config.docker_timeout_seconds * 2
        )

        if (
            health_status != HealthStatus.HEALTHY
            or now - health_timestamp > health_max_age
            or now - lifecycle_timestamp > lifecycle_max_age
        ):
            return False, None

        state = lifecycle.state

        if (
            lifecycle.state_status != DockerStatus.AVAILABLE
            or state is None
            or state.status != ContainerStatus.RUNNING
            or not state.running
            or state.restarting
        ):
            return False, None

        # Identify the current container process lifecycle.
        service_epoch = (
            state.container_id,
            state.started_at,
            state.restart_count
        )

        return True, service_epoch

    def monitor_metrics_once(
        self,
        client: httpx.Client
    ):

        result = self.metrics_monitor.collect(client)

        self.latest_metrics = result

        if result.status != self.previous_metrics_status:

            if result.status == MetricsStatus.AVAILABLE:

                logger.info(
                    "Metrics status: AVAILABLE"
                )

            else:

                logger.warning(
                    "Metrics status: %s",
                    result.status.value
                )

            self.previous_metrics_status = result.status

        if result.counter_reset:

            logger.info(
                "Metrics counter reset detected. "
                "New baseline established."
            )

        # Evaluate stalls only with recent health and Docker evidence.
        healthy, service_epoch = self.get_stall_context()

        previously_alerted = self.stall_detector.alerted

        failure = self.stall_detector.detect(
            result,
            healthy=healthy,
            service_epoch=service_epoch
        )

        if failure is not None:

            # Confirm responsiveness before emitting a stall alert.
            health_result = self.health_monitor.check(client)

            current_healthy, current_epoch = (
                self.get_stall_context()
            )

            if (
                health_result.status == HealthStatus.HEALTHY
                and current_healthy
                and current_epoch == service_epoch
            ):

                self.emit_alert(failure)

            else:

                self.stall_detector.reset()

        if (
            previously_alerted
            and not self.stall_detector.alerted
        ):

            logger.info(
                "Silent stall observation cleared."
            )

    def run_metrics_monitoring(self):

        logger.info(
            "Operational metrics monitoring started."
        )

        with httpx.Client(
            timeout=self.config.timeout_seconds,
            follow_redirects=False,
            trust_env=False
        ) as client:

            while not self.stop_event.is_set():

                started_at = time.monotonic()

                try:

                    self.monitor_metrics_once(client)

                except Exception:

                    self.latest_metrics = (
                        self.metrics_monitor.invalid_result(
                            MetricsStatus.MALFORMED
                        )
                    )

                    self.previous_metrics_status = (
                        MetricsStatus.MALFORMED
                    )

                    self.stall_detector.reset()

                    logger.error(
                        "Unexpected metrics monitoring error."
                    )

                elapsed = time.monotonic() - started_at

                remaining = max(
                    0,
                    self.config.interval_seconds - elapsed
                )

                self.stop_event.wait(remaining)

        logger.info(
            "Operational metrics monitoring stopped."
        )

    def run_docker_monitoring(self):

        logger.info(
            "Docker lifecycle monitoring started."
        )

        with httpx.Client(
            timeout=self.config.docker_timeout_seconds,
            follow_redirects=False,
            trust_env=False
        ) as client:

            while not self.stop_event.is_set():

                started_at = time.monotonic()

                try:

                    self.monitor_docker_once(client)

                except Exception:

                    self.latest_lifecycle_observation = None

                    logger.error(
                        "Unexpected Docker monitoring error."
                    )

                elapsed = time.monotonic() - started_at

                remaining = max(
                    0,
                    self.config.interval_seconds - elapsed
                )

                self.stop_event.wait(remaining)

        logger.info(
            "Docker lifecycle monitoring stopped."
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

        logger.info(
            "Docker timeout: %s seconds",
            self.config.docker_timeout_seconds
        )

        logger.info("GPU log monitoring: ENABLED")

        logger.info(
            "Failure correlation: ENABLED"
        )

        logger.info(
            "Failure correlation window: %s seconds",
            self.failure_correlator.wait_seconds
        )

        logger.info(
            "Operational metrics monitoring: ENABLED"
        )

        logger.info(
            "Silent stall detection: ENABLED"
        )

        logger.info(
            "Silent stall threshold: %s seconds",
            self.config.stall_threshold_seconds
        )

        logger.info(
            "Host OOM simulation monitoring: %s",
            (
                "ENABLED"
                if self.config.simulated_host_oom_enabled
                else "DISABLED"
            )
        )

        docker_thread = Thread(
            target=self.run_docker_monitoring,
            name="docker-monitoring",
            daemon=True
        )

        metrics_thread = Thread(
            target=self.run_metrics_monitoring,
            name="metrics-monitoring",
            daemon=True
        )

        self.delivery_service.start()

        docker_thread.start()
        metrics_thread.start()

        try:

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

                        self.latest_health_observation = None

                        logger.error(
                            "Unexpected monitoring error."
                        )

                    elapsed = time.monotonic() - started_at

                    remaining = max(
                        0,
                        self.config.interval_seconds - elapsed
                    )

                    self.stop_event.wait(remaining)

        finally:

            self.stop_event.set()

            docker_thread.join(
                timeout=(
                    self.config.docker_timeout_seconds * 3
                    + 1
                )
            )

            metrics_thread.join(
                timeout=self.config.timeout_seconds + 1
            )

            if docker_thread.is_alive():

                logger.warning(
                    "Docker monitoring shutdown timed out."
                )

            if metrics_thread.is_alive():

                logger.warning(
                    "Metrics monitoring shutdown timed out."
                )

            self.delivery_service.stop()

        logger.info("Sidecar monitor stopped.")


def main():

    try:

        config = MonitorConfig.from_env()

        delivery_config = DeliveryConfig.from_env()

        if delivery_config.webhook_url is not None:

            raise ValueError(
                "Webhook delivery is not supported."
            )

        channels = []

        if delivery_config.email_recipient is not None:

            channels.append(
                EmailChannel.from_env(
                    delivery_config.email_recipient
                )
            )

        delivery_service = AlertDeliveryService(
            config=delivery_config,
            channels=tuple(channels)
        )

    except ValueError:

        logger.error(
            "Invalid monitor or alert delivery configuration."
        )

        return 1

    monitor = SidecarMonitor(
        config,
        delivery_service=delivery_service
    )

    def handle_shutdown(signum, frame):

        monitor.stop()

    signal.signal(signal.SIGTERM, handle_shutdown)
    signal.signal(signal.SIGINT, handle_shutdown)

    monitor.run()

    return 0


if __name__ == "__main__":

    raise SystemExit(main())