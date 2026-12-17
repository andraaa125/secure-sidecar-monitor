from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DockerStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    NOT_FOUND = "NOT_FOUND"
    TIMEOUT = "TIMEOUT"
    UNREACHABLE = "UNREACHABLE"
    API_ERROR = "API_ERROR"
    INVALID_RESPONSE = "INVALID_RESPONSE"


class ContainerStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    PAUSED = "paused"
    RESTARTING = "restarting"
    REMOVING = "removing"
    EXITED = "exited"
    DEAD = "dead"


class DockerEventAction(str, Enum):
    CREATE = "create"
    START = "start"
    STOP = "stop"
    DIE = "die"
    KILL = "kill"
    OOM = "oom"
    RESTART = "restart"
    DESTROY = "destroy"


class ContainerState(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True
    )

    container_id: str = Field(
        pattern=r"^[a-f0-9]{64}$"
    )

    container_name: Literal["mock-vllm"]

    status: ContainerStatus

    running: bool
    restarting: bool
    oom_killed: bool

    exit_code: int

    started_at: str
    finished_at: str

    restart_count: int = Field(ge=0)


class DockerEvent(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True
    )

    container_id: str = Field(
        pattern=r"^[a-f0-9]{64}$"
    )

    action: DockerEventAction

    timestamp: int = Field(ge=0)
    timestamp_nano: int = Field(ge=0)

    exit_code: int | None = Field(
        default=None,
        ge=0,
        le=255
    )


class ContainerLogs(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        hide_input_in_errors=True
    )

    container_id: str = Field(
        pattern=r"^[a-f0-9]{64}$"
    )

    logs: str = Field(
        max_length=65536
    )


class LifecycleResult(BaseModel):

    model_config = ConfigDict(
        frozen=True,
        extra="forbid"
    )

    state_status: DockerStatus
    events_status: DockerStatus

    state: ContainerState | None = None

    events: tuple[DockerEvent, ...] = ()