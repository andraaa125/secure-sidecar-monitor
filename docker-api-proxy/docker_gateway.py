import time
from itertools import islice

import docker

from config import ProxyConfig


class DockerGateway:

    ALLOWED_EVENTS = frozenset({
        "start",
        "stop",
        "die",
        "kill",
        "oom",
        "restart",
        "destroy",
        "create"
    })

    def __init__(self, config: ProxyConfig):
        self.config = config

        self.client = docker.DockerClient(
            base_url="unix:///var/run/docker.sock",
            version="1.44",
            timeout=config.docker_timeout
        )

    def _get_container(self):
        container = self.client.containers.get(
            self.config.container_name
        )

        if container.name != self.config.container_name:
            raise PermissionError("Container access denied.")

        return container

    @staticmethod
    def parse_exit_code(value) -> int | None:

        if (
            isinstance(value, str)
            and value.isascii()
            and value.isdecimal()
            and len(value) <= 3
        ):
            value = int(value)

        if type(value) is int and 0 <= value <= 255:
            return value

        return None

    def get_state(self) -> dict:

        container = self._get_container()
        state = container.attrs.get("State", {})

        return {
            "container_id": container.id,
            "container_name": container.name,
            "status": state.get("Status"),
            "running": state.get("Running", False),
            "restarting": state.get("Restarting", False),
            "oom_killed": state.get("OOMKilled", False),
            "exit_code": state.get("ExitCode"),
            "started_at": state.get("StartedAt"),
            "finished_at": state.get("FinishedAt"),
            "restart_count": container.attrs.get(
                "RestartCount", 0
            )
        }

    def get_events(self) -> list[dict]:

        until = int(time.time())
        since = until - self.config.event_window_seconds

        stream = self.client.events(
            since=since,
            until=until,
            decode=True,
            filters={
                "type": "container",
                "container": self.config.container_name,
                "event": list(self.ALLOWED_EVENTS)
            }
        )

        events = []

        try:
            for event in islice(
                stream, self.config.max_events
            ):
                actor = event.get("Actor", {})
                attributes = actor.get("Attributes", {})
                action = event.get("Action")

                if attributes.get("name") != (
                    self.config.container_name
                ):
                    continue

                if action not in self.ALLOWED_EVENTS:
                    continue

                exit_code = None

                if action == "die":
                    exit_code = self.parse_exit_code(
                        attributes.get("exitCode")
                    )

                events.append({
                    "container_id": actor.get("ID"),
                    "action": action,
                    "timestamp": event.get("time"),
                    "timestamp_nano": event.get("timeNano"),
                    "exit_code": exit_code
                })

        finally:
            stream.close()

        return events

    def get_logs(self) -> dict:

        container = self._get_container()

        since = int(time.time()) - (
            self.config.event_window_seconds
        )

        stream = container.logs(
            stdout=True,
            stderr=True,
            timestamps=True,
            since=since,
            tail=self.config.log_tail,
            stream=True,
            follow=False
        )

        collected = bytearray()

        try:
            for chunk in stream:

                remaining = (
                    self.config.max_log_bytes
                    - len(collected)
                )

                if remaining <= 0:
                    break

                collected.extend(chunk[:remaining])

                if len(collected) >= self.config.max_log_bytes:
                    break

        finally:
            stream.close()

        return {
            "container_id": container.id,
            "logs": collected.decode(
                "utf-8",
                errors="replace"
            )
        }

    def close(self):
        self.client.close()