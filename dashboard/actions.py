"""Fixed demo actions. No arbitrary shell input or Docker socket in the browser."""
import subprocess
import time
from pathlib import Path
from threading import Event, Lock, Thread

import httpx

ROOT = Path(__file__).resolve().parents[1]
MOCK = "http://127.0.0.1:8000"
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml"]
CRASH_COMPOSE = COMPOSE + ["-f", "docker-compose.crash-test.yml"]
OOM_COMPOSE = COMPOSE + ["-f", "docker-compose.container-oom-test.yml"]

ACTIONS = {
    "gpu_oom": "GPU memory exhaustion",
    "cuda_error": "CUDA failure",
    "host_oom": "Host memory exhaustion (simulated)",
    "unavailable": "Service unavailable",
    "unresponsive": "Service unresponsive",
    "silent_stall": "Silent generation stall",
    "restart": "Container restart",
    "recreate": "Container recreation",
    "crash": "Service crash",
    "container_oom": "Container OOM (64 MiB limit)",
    "restore": "Restore healthy state",
}


def docker(args, timeout=30):
    result = subprocess.run(
        args, cwd=ROOT, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace",
        timeout=timeout, check=True, shell=False,
    )
    return result.stdout.strip()


def client(timeout=8):
    return httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False)


def simulate(mode):
    with client() as http:
        response = http.post(f"{MOCK}/simulate/{mode}")
        response.raise_for_status()
        value = response.json()
        if value.get("simulation") != mode:
            raise RuntimeError("Simulation not activated")


def reset():
    with client() as http:
        response = http.post(f"{MOCK}/simulate/reset")
        response.raise_for_status()
        if response.json().get("status") != "healthy":
            raise RuntimeError("Reset not acknowledged")


def running():
    return docker(
        ["docker", "inspect", "mock-vllm", "--format", "{{.State.Running}}"],
        timeout=5,
    ) == "true"


def wait_healthy(timeout=20):
    end = time.monotonic() + timeout
    with client(timeout=2) as http:
        while time.monotonic() < end:
            try:
                if http.get(f"{MOCK}/health").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
    raise RuntimeError("Service is not healthy")


def restore(advanced=False):
    limits = docker([
        "docker", "inspect", "mock-vllm", "--format",
        "{{.HostConfig.Memory}}:{{.HostConfig.MemorySwap}}"
    ], timeout=5)
    if limits != "268435456:268435456":
        # Never restart an unexpected allocator configuration.
        normal = CRASH_COMPOSE if advanced else COMPOSE
        docker(normal + ["up", "-d", "--no-deps", "--force-recreate", "mock-vllm"], timeout=45)
        wait_healthy()
        return
    if not running():
        docker(["docker", "start", "mock-vllm"])
        wait_healthy()
    else:
        reset()
        wait_healthy()


def crash():
    # The mock's existing, demo-only endpoint exits its own process.
    try:
        with client(timeout=5) as http:
            response = http.post(f"{MOCK}/simulate/crash")
            if response.status_code >= 400:
                raise RuntimeError("Crash simulation unavailable")
    except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ReadTimeout):
        pass

    end = time.monotonic() + 8
    while time.monotonic() < end:
        state = docker([
            "docker", "inspect", "mock-vllm", "--format",
            "{{.State.Running}}:{{.State.ExitCode}}"
        ], timeout=5)
        if state == "false:1":
            return
        time.sleep(0.4)
    raise RuntimeError("Expected controlled crash was not observed")


def container_oom(stop):
    # Never start the allocator until Docker's effective limits are verified.
    try:
        docker(OOM_COMPOSE + [
            "up", "--no-start", "--no-deps", "--force-recreate", "mock-vllm"
        ], timeout=45)

        limits = docker([
            "docker", "inspect", "mock-vllm", "--format",
            "{{.HostConfig.Memory}}:{{.HostConfig.MemorySwap}}"
        ], timeout=5)
        if limits != "67108864:67108864":
            raise RuntimeError("Unexpected memory limits")

        docker(["docker", "start", "mock-vllm"])
        end = time.monotonic() + 35
        while not stop.is_set() and time.monotonic() < end:
            state = docker([
                "docker", "inspect", "mock-vllm", "--format",
                "{{.State.Running}}:{{.State.OOMKilled}}"
            ], timeout=5)
            if state == "false:true":
                # Preserve the evidence across at least one lifecycle poll.
                stop.wait(10)
                return
            if state.startswith("false:"):
                break
            stop.wait(1)

        raise RuntimeError("Expected container OOM was not observed")
    finally:
        docker(CRASH_COMPOSE + [
            "up", "-d", "--no-deps", "--force-recreate", "mock-vllm"
        ], timeout=45)
        wait_healthy()


def silent_stall(stop):
    simulate("silent_stall")

    def send_request():
        try:
            with client(timeout=65) as http:
                http.post(f"{MOCK}/v1/chat/completions", json={
                    "model": "mock-model",
                    "messages": [
                        {"role": "user", "content": "Synthetic dashboard stall test"}
                    ],
                })
        except httpx.HTTPError:
            pass

    worker = Thread(target=send_request, daemon=True)
    worker.start()
    try:
        stop.wait(42)
    finally:
        reset()
        worker.join(timeout=15)


class Actions:

    def __init__(self, history, advanced=False):
        self.history = history
        self.advanced = advanced
        self.lock = Lock()
        self.stop_event = Event()
        self.active = None
        self.last = "Ready"
        self.worker = None
        self.closing = False

    def snapshot(self):
        with self.lock:
            return {"active": self.active, "message": self.last, "advanced": self.advanced}

    def start(self, action):
        if action not in ACTIONS:
            raise ValueError("Unsupported action")
        if action in ("host_oom", "crash", "container_oom", "recreate") and not self.advanced:
            raise ValueError("Advanced demo controls not configured")
        with self.lock:
            if self.active or self.closing:
                raise RuntimeError("Another scenario is running")
            self.active = action
            self.last = f"Running: {ACTIONS[action]}"
            self.worker = Thread(target=self.execute, args=(action,), daemon=True)
            self.worker.start()

    def execute(self, action):
        label = ACTIONS[action]
        try:
            self.history.event(label, "TEST_REQUESTED")
            if action == "restore":
                restore(self.advanced)
            elif action == "restart":
                docker(COMPOSE + ["restart", "mock-vllm"])
                wait_healthy()
            elif action == "recreate":
                docker(CRASH_COMPOSE + [
                    "up", "-d", "--no-deps", "--force-recreate", "mock-vllm"
                ], timeout=45)
                wait_healthy()
            elif action == "crash":
                crash()
            elif action == "container_oom":
                container_oom(self.stop_event)
            elif action == "silent_stall":
                silent_stall(self.stop_event)
            else:
                simulate(action)

            status = "TEST_COMPLETED"
            message = f"Action completed: {label}"
        except Exception:
            # Do not expose subprocess output, credentials or response bodies.
            status = "TEST_ERROR"
            message = f"Action failed: {label}"
        finally:
            self.history.event(label, status)
            with self.lock:
                self.last = message
                self.active = None

    def shutdown(self):
        with self.lock:
            self.closing = True
            self.stop_event.set()
            worker = self.worker
        if worker:
            worker.join(timeout=100)
        return worker is None or not worker.is_alive()
