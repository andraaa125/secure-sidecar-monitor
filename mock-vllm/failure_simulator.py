import logging
from enum import Enum
from threading import Lock


logger = logging.getLogger("uvicorn.error")


class FailureMode(str, Enum):
    HEALTHY = "healthy"
    UNAVAILABLE = "unavailable"
    UNRESPONSIVE = "unresponsive"
    GPU_OOM = "gpu_oom"
    CUDA_ERROR = "cuda_error"
    HOST_OOM = "host_oom"
    SILENT_STALL = "silent_stall"


class FailureSimulator:

    def __init__(self):
        self._mode = FailureMode.HEALTHY
        self._lock = Lock()

    def get_mode(self) -> FailureMode:
        with self._lock:
            return self._mode

    def set_mode(self, mode: FailureMode):
        with self._lock:
            self._mode = mode

        if mode == FailureMode.GPU_OOM:
            logger.error(
                "torch.OutOfMemoryError: CUDA out of memory."
            )

        elif mode == FailureMode.CUDA_ERROR:
            logger.error(
                "RuntimeError: CUDA error: device-side assert triggered"
            )

        elif mode == FailureMode.HOST_OOM:
            logger.error(
                "SIMULATED HOST OOM: System memory exhausted"
            )

    def reset(self):
        self.set_mode(FailureMode.HEALTHY)


simulator = FailureSimulator()