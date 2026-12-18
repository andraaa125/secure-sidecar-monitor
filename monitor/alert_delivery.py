import logging
import time

from enum import Enum
from queue import Queue, Empty, Full
from threading import Event, Lock, Thread
from typing import Protocol

from pydantic import ValidationError

from alert_model import Alert
from delivery_config import DeliveryConfig, ChannelName
from delivery_control import ChannelControl


logger = logging.getLogger("sidecar-monitor.delivery")


class DeliveryResult(str, Enum):
    DELIVERED = "DELIVERED"
    TRANSIENT_FAILURE = "TRANSIENT_FAILURE"
    PERMANENT_FAILURE = "PERMANENT_FAILURE"


class QueueStatus(str, Enum):
    QUEUED = "QUEUED"
    QUEUE_FULL = "QUEUE_FULL"
    STOPPED = "STOPPED"
    DISABLED = "DISABLED"


class DeliveryChannel(Protocol):

    @property
    def name(self) -> ChannelName:
        ...

    @property
    def destination(self) -> str:
        ...

    def send(self, alert: Alert) -> DeliveryResult:
        ...


class AlertDeliveryService:

    def __init__(
        self,
        config: DeliveryConfig,
        channels: tuple[DeliveryChannel, ...] = ()
    ):

        self.config = config
        self.channel_control = ChannelControl.from_env()

        self.channels = {}
        self.queues = {}
        self.workers = {}

        self.stop_event = Event()
        self.lock = Lock()
        self.started = False

        authorized = config.enabled_destinations()

        for channel in channels:

            if not isinstance(channel.name, ChannelName):

                raise ValueError("Unsupported delivery channel.")

            if channel.name in self.channels:

                raise ValueError("Duplicate delivery channel.")

            if (
                channel.name not in authorized
                or channel.destination != authorized[channel.name]
            ):

                raise ValueError(
                    "Unauthorized delivery destination."
                )

            self.channels[channel.name] = channel

            self.queues[channel.name] = Queue(
                maxsize=config.queue_capacity
            )

        if set(self.channels) != set(authorized):

            raise ValueError(
                "Enabled delivery channel is not configured."
            )

    @staticmethod
    def validate_alert(alert: Alert) -> Alert:

        if type(alert) is not Alert:

            raise ValueError(
                "Only structured alert objects are accepted."
            )

        try:

            # Revalidate the actual fields instead of trusting
            # an already constructed model instance.
            values = {
                name: getattr(alert, name)
                for name in Alert.model_fields
            }

            return Alert.model_validate(
                values,
                strict=True
            )

        except (
            ValidationError,
            AttributeError,
            ValueError,
            TypeError
        ):

            raise ValueError(
                "Invalid structured alert."
            ) from None

    def start(self):

        with self.lock:

            if self.stop_event.is_set():

                raise RuntimeError(
                    "Delivery service has been stopped."
                )

            if self.started:
                return

            self.started = True

            if not self.channels:

                logger.info("Alert delivery: DISABLED")

                return

            for name in self.channels:

                worker = Thread(
                    target=self.run_worker,
                    args=(name,),
                    name=f"delivery-{name.value}",
                    daemon=True
                )

                self.workers[name] = worker

                worker.start()

                logger.info(
                    "Alert delivery channel enabled: %s",
                    name.value
                )

    def submit(
        self,
        alert: Alert
    ) -> dict[ChannelName, QueueStatus]:

        validated_alert = self.validate_alert(alert)

        outcomes = {}

        with self.lock:

            if not self.queues:

                logger.info(
                    "External delivery disabled | Alert ID: %s",
                    validated_alert.alert_id
                )

                return outcomes

            for name, queue in self.queues.items():

                if (
                    not self.started
                    or self.stop_event.is_set()
                ):

                    outcomes[name] = QueueStatus.STOPPED

                elif not self.channel_control.enabled(name.value):
                    outcomes[name] = QueueStatus.DISABLED
                else:

                    try:

                        queue.put_nowait(validated_alert)

                        outcomes[name] = QueueStatus.QUEUED

                    except Full:

                        outcomes[name] = QueueStatus.QUEUE_FULL

                status = outcomes[name]

                log_method = (
                    logger.info
                    if status == QueueStatus.QUEUED
                    else logger.warning
                )

                log_method(
                    "Delivery queue status: %s | "
                    "Channel: %s | Alert ID: %s",
                    status.value,
                    name.value,
                    validated_alert.alert_id
                )

        return outcomes

    def deliver(
        self,
        name: ChannelName,
        alert: Alert
    ):

        channel = self.channels[name]

        for attempt in range(
            1,
            self.config.max_attempts + 1
        ):

            if self.stop_event.is_set():

                self.log_undelivered(
                    name,
                    alert,
                    "UNDELIVERED_SHUTDOWN"
                )

                return

            if not self.channel_control.enabled(name.value):
                self.log_undelivered(name, alert, "CHANNEL_DISABLED")
                return

            try:

                result = channel.send(alert)

            except Exception:

                # Never log exception bodies from external services.
                result = DeliveryResult.PERMANENT_FAILURE

            if not isinstance(result, DeliveryResult):

                result = DeliveryResult.PERMANENT_FAILURE

            logger.info(
                "Delivery attempt: %s | "
                "Channel: %s | Alert ID: %s | Result: %s",
                attempt,
                name.value,
                alert.alert_id,
                result.value
            )

            if result == DeliveryResult.DELIVERED:
                return

            if result == DeliveryResult.PERMANENT_FAILURE:

                self.log_undelivered(
                    name,
                    alert,
                    "PERMANENT_FAILURE"
                )

                return

            if attempt >= self.config.max_attempts:

                self.log_undelivered(
                    name,
                    alert,
                    "RETRY_EXHAUSTED"
                )

                return

            delay = min(
                self.config.retry_delay_seconds
                * (2 ** (attempt - 1)),
                10.0
            )

            if self.stop_event.wait(delay):

                self.log_undelivered(
                    name,
                    alert,
                    "UNDELIVERED_SHUTDOWN"
                )

                return

    def log_undelivered(
        self,
        name: ChannelName,
        alert: Alert,
        reason: str
    ):

        logger.warning(
            "Undelivered alert | Channel: %s | "
            "Alert ID: %s | Status: %s",
            name.value,
            alert.alert_id,
            reason
        )

    def run_worker(self, name: ChannelName):

        queue = self.queues[name]

        while not self.stop_event.is_set():

            try:

                alert = queue.get(timeout=0.25)

            except Empty:

                continue

            try:

                self.deliver(name, alert)

            finally:

                queue.task_done()

    def stop(self):

        with self.lock:

            self.stop_event.set()

        deadline = (
            time.monotonic()
            + self.config.shutdown_timeout_seconds
        )

        for worker in self.workers.values():

            remaining = max(
                0,
                deadline - time.monotonic()
            )

            worker.join(timeout=remaining)

        # Explicitly record queued alerts that could not be sent.
        for name, queue in self.queues.items():

            while True:

                try:

                    alert = queue.get_nowait()

                except Empty:

                    break

                try:

                    self.log_undelivered(
                        name,
                        alert,
                        "UNDELIVERED_SHUTDOWN"
                    )

                finally:

                    queue.task_done()

        for name, worker in self.workers.items():

            if worker.is_alive():

                logger.warning(
                    "Delivery worker shutdown timed out | "
                    "Channel: %s",
                    name.value
                )