from collections import OrderedDict

import httpx
from pydantic import TypeAdapter, ValidationError

from docker_models import (
    ContainerState,
    DockerEvent,
    DockerStatus,
    LifecycleResult
)


class DockerMonitor:

    MAX_RESPONSE_BYTES = 131072
    MAX_EVENTS = 200
    MAX_TRACKED_EVENTS = 4096

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

        self.event_adapter = TypeAdapter(
            list[DockerEvent]
        )

        self.seen_events = OrderedDict()

    def _request(
        self,
        client: httpx.Client,
        path: str
    ) -> tuple[DockerStatus, bytes | None]:

        try:
            with client.stream(
                "GET",
                f"{self.base_url}{path}"
            ) as response:

                if response.status_code == 404:
                    return DockerStatus.NOT_FOUND, None

                if response.status_code != 200:
                    return DockerStatus.API_ERROR, None

                content = bytearray()

                for chunk in response.iter_bytes():

                    if (
                        len(content) + len(chunk)
                        > self.MAX_RESPONSE_BYTES
                    ):
                        return (
                            DockerStatus.INVALID_RESPONSE,
                            None
                        )

                    content.extend(chunk)

                return DockerStatus.AVAILABLE, bytes(content)

        except httpx.TimeoutException:
            return DockerStatus.TIMEOUT, None

        except httpx.RequestError:
            return DockerStatus.UNREACHABLE, None

    def get_state(
        self,
        client: httpx.Client
    ) -> tuple[DockerStatus, ContainerState | None]:

        status, content = self._request(
            client,
            "/state"
        )

        if status != DockerStatus.AVAILABLE:
            return status, None

        try:
            state = ContainerState.model_validate_json(
                content
            )

            return DockerStatus.AVAILABLE, state

        except ValidationError:
            return DockerStatus.INVALID_RESPONSE, None

    def get_events(
        self,
        client: httpx.Client
    ) -> tuple[DockerStatus, tuple[DockerEvent, ...]]:

        status, content = self._request(
            client,
            "/events"
        )

        if status != DockerStatus.AVAILABLE:
            return status, ()

        try:
            events = self.event_adapter.validate_json(
                content
            )

        except ValidationError:
            return DockerStatus.INVALID_RESPONSE, ()

        if len(events) > self.MAX_EVENTS:
            return DockerStatus.INVALID_RESPONSE, ()

        events.sort(
            key=lambda event: event.timestamp_nano
        )

        new_events = []

        for event in events:

            event_key = (
                event.container_id,
                event.action.value,
                event.timestamp_nano
            )

            if event_key in self.seen_events:
                continue

            self.seen_events[event_key] = None

            new_events.append(event)

            while (
                len(self.seen_events)
                > self.MAX_TRACKED_EVENTS
            ):
                self.seen_events.popitem(last=False)

        return (
            DockerStatus.AVAILABLE,
            tuple(new_events)
        )

    def collect(
        self,
        client: httpx.Client
    ) -> LifecycleResult:

        state_status, state = self.get_state(client)

        events_status, events = self.get_events(client)

        return LifecycleResult(
            state_status=state_status,
            events_status=events_status,
            state=state,
            events=events
        )