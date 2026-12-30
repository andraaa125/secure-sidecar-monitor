"""Fixed demo actions. No arbitrary shell input or Docker socket in the browser."""
import subprocess
import time
from datetime import datetime, timezone
from uuid import uuid4
import re
from pathlib import Path
from threading import Event, Lock, Thread

import httpx

ROOT = Path(__file__).resolve().parents[1]
MOCK = "http://127.0.0.1:8000"
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml"]
CRASH_COMPOSE = COMPOSE + ["-f", "docker-compose.crash-test.yml"]
OOM_COMPOSE = COMPOSE + ["-f", "docker-compose.container-oom-test.yml"]

# Fixed, local demo actions. Hardware errors are injected only as mock-service
# signals, never by exhausting the physical host or GPU.
ACTIONS = {
    "container_oom": "Container OOM",
    "crash": "Service crash",
    "silent_stall": "Silent stall",
    "unavailable": "Service unavailable",
    "unresponsive": "Service unresponsive",
    "restart": "Container restart",
    "recreate": "Container recreation",
    "host_oom": "Host OOM (simulated)",
    "gpu_oom": "GPU OOM (simulated)",
    "cuda_error": "CUDA error (simulated)",
    "restore": "Recover target",
}
EXPECTED_ALERT = {
    "container_oom": "CONTAINER_OOM",
    "crash": "SERVICE_CRASH",
    "silent_stall": "SILENT_STALL",
    "unavailable": "SERVICE_UNAVAILABLE",
    "unresponsive": "SERVICE_UNRESPONSIVE",
    "restart": "CONTAINER_RESTART",
    "recreate": "CONTAINER_RESTART",
    "host_oom": "HOST_OOM",
    "gpu_oom": "GPU_OOM",
    "cuda_error": "CUDA_ERROR",
}
HARDWARE_TESTS = frozenset(("host_oom", "gpu_oom", "cuda_error"))
LIFECYCLE_TESTS = frozenset(("restart", "recreate"))
ADVANCED_TESTS = frozenset(("host_oom", "crash", "container_oom", "recreate"))


def docker(args, timeout=30, env=None):
    result = subprocess.run(
        args, cwd=ROOT, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace",
        timeout=timeout, check=True, shell=False, env=env,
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


def probe_generation():
    # Interactive local AI launch verifies the actual model-serving path;
    # normal container regression tests retain the fast synthetic check.
    import os
    real = os.environ.get("DASHBOARD_LOCAL_AI") == "true"
    with client(timeout=100 if real else 8) as http:
        reply = http.post(f"{MOCK}/v1/chat/completions", json={
            "model": "dashboard-demo" if real else "mock-model",
            "messages": [{"role": "user", "content": "Reply with only OK." if real else "Recovery check"}],
        })
        reply.raise_for_status()
        value = reply.json()
        if not isinstance(value, dict) or not value.get("choices"):
            raise RuntimeError("Generation check failed")


def recreate_normal(advanced):
    normal = CRASH_COMPOSE if advanced else COMPOSE
    docker(normal + ["up", "-d", "--no-deps", "--force-recreate", "mock-vllm"], timeout=45)
    wait_healthy()


def restore(advanced=False, progress=None, force_recreate=False):
    # A known allocator container must never be restarted. Recreate it once.
    notify = progress or (lambda message: None)
    if force_recreate:
        notify("Replacing the test container with its normal 256 MiB configuration")
        recreate_normal(advanced)
        return
    notify("Inspecting the target container")
    try:
        limits = docker([
            "docker", "inspect", "mock-vllm", "--format",
            "{{.HostConfig.Memory}}:{{.HostConfig.MemorySwap}}"
        ], timeout=5)
        if limits == "268435456:268435456":
            if not running():
                notify("Starting the stopped service")
                docker(["docker", "start", "mock-vllm"], timeout=15)
            else:
                notify("Clearing the controlled service fault")
                reset()
            notify("Checking that the HTTP health endpoint responds")
            wait_healthy()
            return
    except Exception:
        pass
    notify("Replacing the test container with its normal 256 MiB configuration")
    recreate_normal(advanced)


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


def container_oom(stop, telemetry=None, on_fault=None, on_recover=None, recover=True, progress=None):
    # Never start the allocator until Docker's effective limits are verified.
    notify = progress or (lambda message: None)
    try:
        notify("Preparing a replacement container with a 64 MiB limit")
        docker(OOM_COMPOSE + [
            "up", "--no-start", "--no-deps", "--force-recreate", "mock-vllm"
        ], timeout=45)

        identifier = docker(["docker", "inspect", "--format", "{{.Id}}", "mock-vllm"], timeout=5)
        if not re.fullmatch(r"[0-9a-f]{64}", identifier):
            raise RuntimeError("Unexpected container identity")
        limits = docker([
            "docker", "inspect", identifier, "--format",
            "{{.HostConfig.Memory}}:{{.HostConfig.MemorySwap}}"
        ], timeout=5)
        if limits != "67108864:67108864":
            raise RuntimeError("Unexpected memory limits")

        if telemetry is not None:
            telemetry.start_oom(identifier)
        notify("Starting the memory-limited container; allocating RAM gradually")
        docker(["docker", "start", identifier])
        end = time.monotonic() + 85
        while not stop.is_set() and time.monotonic() < end:
            state = docker([
                "docker", "inspect", identifier, "--format",
                "{{.State.Running}}:{{.State.OOMKilled}}:{{.State.ExitCode}}"
            ], timeout=5)
            if state.startswith("false:true:"):
                # Capture real OOM evidence before the test container is replaced.
                if telemetry is not None:
                    try:
                        telemetry.confirm_oom(identifier, int(state.rsplit(":", 1)[1]))
                    except Exception:
                        pass
                # Preserve the killed state until independently detected (or deadline).
                if on_fault:
                    on_fault()
                else:
                    stop.wait(10)
                return
            if state.startswith("false:"):
                break
            stop.wait(1)

        raise RuntimeError("Expected container OOM was not observed")
    finally:
        if recover:
            if on_recover:
                on_recover()
            docker(CRASH_COMPOSE + [
                "up", "-d", "--no-deps", "--force-recreate", "mock-vllm"
            ], timeout=45)
            wait_healthy()


def begin_stall():
    # This holds a genuine HTTP generation request open; it does not fabricate an alert.
    simulate("silent_stall")

    def send_request():
        try:
            with client(timeout=110) as http:
                http.post(f"{MOCK}/v1/chat/completions", json={
                    "model": "mock-model",
                    "messages": [{"role": "user", "content": "Stall test"}],
                }).raise_for_status()
        except httpx.HTTPError:
            pass

    worker = Thread(target=send_request, daemon=True)
    worker.start()
    return worker


def container_identity():
    """Only local, fixed Docker identity/start-time metadata is used."""
    value = docker([
        "docker", "inspect", "mock-vllm", "--format",
        "{{.Id}}|{{.State.StartedAt}}"
    ], timeout=5)
    parts = value.split("|")
    if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z", parts[1]
    ):
        raise RuntimeError("Unexpected Docker identity or start time")
    return {"id": parts[0], "started_at": parts[1]}


def change_lifecycle(action, advanced=False):
    """Distinguish a real restart from a replacement via Docker evidence."""
    if action not in LIFECYCLE_TESTS:
        raise ValueError("Unsupported lifecycle action")
    if action == "restart":
        limits = docker([
            "docker", "inspect", "mock-vllm", "--format",
            "{{.HostConfig.Memory}}:{{.HostConfig.MemorySwap}}"
        ], timeout=5)
        if limits != "268435456:268435456":
            raise RuntimeError("Unexpected target memory configuration; restart refused")
    before = container_identity()
    if action == "restart":
        docker(COMPOSE + ["restart", "mock-vllm"], timeout=45)
    else:
        normal = CRASH_COMPOSE if advanced else COMPOSE
        docker(normal + ["up", "-d", "--no-deps", "--force-recreate", "mock-vllm"], timeout=45)
    after = container_identity()
    if not running():
        raise RuntimeError("Container did not restart")
    if action == "restart" and (before["id"] != after["id"] or before["started_at"] == after["started_at"]):
        raise RuntimeError("Docker did not confirm a restart")
    if action == "recreate" and before["id"] == after["id"]:
        raise RuntimeError("Docker did not confirm a replacement")
    return {"before": before, "after": after}


def confirm_unresponsive():
    """Observe a real local HTTP timeout without breaking the host network."""
    with client(timeout=3) as http:
        try:
            http.get(f"{MOCK}/health")
        except httpx.TimeoutException:
            return
    raise RuntimeError("Expected HTTP timeout not observed")


def confirm_mock_generation_failure():
    """Confirm the mock generation endpoint returns 500 for a hardware test.

    This is real HTTP behavior in the test service, not real hardware evidence.
    Only the status code is retained; no response body or prompt is recorded.
    """
    with client(timeout=5) as http:
        response = http.post(f"{MOCK}/v1/chat/completions", json={
            "model": "mock-model",
            "messages": [{"role": "user", "content": "Hardware fault test"}],
        })
        if response.status_code != 500:
            raise RuntimeError("Expected mock generation failure not observed")


def stamp():
    return datetime.now(timezone.utc).isoformat()


def matched_alert(snapshot, expected, started_at):
    # Correlation is by expected type and timestamp of this controlled test.
    start = datetime.fromisoformat(started_at)
    matches = []
    for item in snapshot.get("timeline", []):
        if item.get("kind") != "alert" or item.get("failure_type") != expected:
            continue
        try:
            ts = datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
            if ts >= start:
                matches.append((ts, item))
        except (ValueError, KeyError, TypeError):
            continue
    return min(matches, key=lambda x: x[0])[1] if matches else None


class Actions:
    """One bounded fault/recovery workflow at a time, fixed target only."""

    def __init__(self, history, advanced=False, telemetry=None, interactive=False):
        self.history = history
        self.advanced = advanced
        self.telemetry = telemetry
        self.test = None
        self.lock = Lock()
        self.stop_event = Event()
        self.active = None
        self.last = "Ready"
        self.worker = None
        self.closing = False
        self.stall_threshold_seconds = 30
        self.interactive = interactive
        self.stall_request = Event()

    def snapshot(self):
        with self.lock:
            return {"active": self.active, "message": self.last, "advanced": self.advanced,
                    "test": {**self.test, "updates": list(self.test["updates"])} if self.test else None}

    def start(self, action):
        if action not in ACTIONS:
            raise ValueError("Unsupported action")
        if action in ADVANCED_TESTS and not self.advanced:
            raise ValueError("Advanced demo controls not configured")
        if action != "restore":
            current = self.history.snapshot()
            if not current.get("monitor_online") or current.get("health") != "HEALTHY":
                raise ValueError("Start from a healthy monitored target")
        with self.lock:
            if self.active or self.closing:
                raise RuntimeError("Another scenario is running")
            self.active = action
            self.stall_request.clear()
            if action != "restore":
                self.test = {
                    "id": str(uuid4()), "action": action, "label": ACTIONS[action],
                    "started_at": stamp(), "finished_at": None, "result": None,
                    "phase": "running", "fault_at": None, "detected_at": None,
                    "alert_id": None, "recovery_started_at": None, "restored_at": None,
                    "recovery_error": False, "detail": "Checking initial service health", "updates": [],
                    "simulated": action in HARDWARE_TESTS, "lifecycle": None,
                    "generation_failure_verified": False, "stall_threshold_seconds": self.stall_threshold_seconds,
                    "chat_submitted_at": None, "chat_deadline": None,
                }
            self.last = f"Running: {ACTIONS[action]}"
            self.worker = Thread(target=self.execute, args=(action,), daemon=True)
            self.worker.start()

    def register_chat(self):
        """Claim exactly one submission for a manually armed silent stall."""
        with self.lock:
            if self.active != "silent_stall" or not self.interactive:
                return
            if not self.test or self.test["phase"] != "awaiting_chat":
                raise RuntimeError("Wait until the silent stall is armed")
            if time.monotonic() >= self._chat_deadline:
                raise RuntimeError("Stall test submission window expired")
            self.test.update(phase="chat_submitted", chat_submitted_at=stamp())
            self.stall_request.set()

    def arm_interactive_stall(self):
        simulate("silent_stall")
        from datetime import timedelta
        with self.lock:
            self._chat_deadline = time.monotonic() + 40
            self.test.update(phase="awaiting_chat",
                             chat_deadline=(datetime.now(timezone.utc)+timedelta(seconds=40)).isoformat())
        self.progress("Silent stall armed. Send a chat message within 40 seconds.")
        while not self.stop_event.is_set():
            if self.stall_request.wait(0.2):
                return True
            if time.monotonic() >= self._chat_deadline:
                with self.lock:
                    if self.stall_request.is_set():
                        return True
                    self.test.update(phase="expired", chat_deadline=None)
                break
        self.progress("No chat request submitted; restoring without claiming a detection")
        return False

    def phase(self, phase, **fields):
        with self.lock:
            if self.test:
                self.test.update(phase=phase, **fields)

    def progress(self, message):
        with self.lock:
            self.last = message
            if self.test:
                self.test["detail"] = message
                self.test["updates"] = (self.test["updates"] + [{"t": stamp(), "message": message}])[-12:]

    def await_alert(self, action, timeout):
        self.phase("fault", fault_at=stamp())
        messages = {
            "container_oom": "Docker confirmed that the memory limit killed the process",
            "crash": "Docker confirmed that the service process exited",
            "unavailable": "HTTP probe confirmed a 503 unavailable response",
            "silent_stall": "A real request is pending; waiting for the stall threshold",
            "unresponsive": "Local health probe confirmed a response timeout",
            "restart": "Docker confirmed the same container started again",
            "recreate": "Docker confirmed the target has a new container identity",
            "host_oom": "Mock host OOM log signal injected; generation returns HTTP 500",
            "gpu_oom": "Mock GPU OOM log signal injected; generation returns HTTP 500",
            "cuda_error": "Mock CUDA error log signal injected; generation returns HTTP 500",
        }
        self.progress(messages[action])
        self.progress("Waiting for the independent monitor to report the event")
        with self.lock:
            start = self.test.get("chat_submitted_at") or self.test["started_at"]
        deadline = time.monotonic() + timeout
        while not self.stop_event.is_set() and time.monotonic() < deadline:
            try:
                alert = matched_alert(self.history.snapshot(), EXPECTED_ALERT[action], start)
                if alert:
                    self.phase("detected", detected_at=alert["timestamp"], alert_id=alert["alert_id"])
                    self.progress("Independent monitor recorded the expected alert")
                    # Give a person time to try chat while the fault still exists.
                    # Stalls already have a pending user request. Lifecycle changes
                    # cannot be held artificially after Docker has completed them.
                    hold = 9 if self.interactive and action not in LIFECYCLE_TESTS | {"silent_stall"} else 2
                    self.stop_event.wait(hold)
                    return alert
            except Exception:
                pass
            self.stop_event.wait(0.7)
        return None

    def recovering(self):
        self.phase("recovering", recovery_started_at=stamp())
        self.progress("Recovering the target automatically")

    def execute(self, action):
        label = ACTIONS[action]
        alert = None
        fault_ok = False
        recovered = False
        needs_recovery = False
        stall_worker = None
        try:
            self.history.event(label, "TEST_REQUESTED")
            if action == "restore":
                self.recovering()
                with self.lock:
                    was_oom = self.test is not None and self.test["action"] == "container_oom"
                restore(self.advanced, self.progress, was_oom)
                self.progress("Verifying a real generation request")
                probe_generation()
                recovered = True
                fault_ok = True
            else:
                # The UI also checks health, but the worker independently verifies
                # actual HTTP reachability before touching the target.
                wait_healthy(timeout=5)
                if self.stop_event.is_set():
                    raise RuntimeError("Dashboard shutting down")
                needs_recovery = True
                if action == "container_oom":
                    def observed():
                        nonlocal alert
                        alert = self.await_alert(action, 26)
                    # Unified recovery follows, whether allocation succeeds or fails.
                    container_oom(self.stop_event, self.telemetry, on_fault=observed,
                                  recover=False, progress=self.progress)
                    fault_ok = True
                else:
                    if action == "crash":
                        self.progress("Stopping the service process inside the container")
                        crash()  # actual PID 1 exits with nonzero code
                        fault_ok = True
                        alert = self.await_alert(action, 30)
                    elif action == "unavailable":
                        self.progress("Making the service report HTTP 503")
                        simulate("unavailable")
                        with client(timeout=3) as http:
                            if http.get(f"{MOCK}/health").status_code != 503:
                                raise RuntimeError("Expected HTTP 503 not observed")
                        fault_ok = True
                        alert = self.await_alert(action, 22)
                    elif action == "silent_stall":
                        if self.interactive:
                            if self.arm_interactive_stall():
                                alert = self.await_alert(action, self.stall_threshold_seconds + 25)
                        else:
                            self.progress("Sending a request that cannot make generation progress")
                            stall_worker = begin_stall()
                            alert = self.await_alert(action, self.stall_threshold_seconds + 25)
                        fault_ok = alert is not None
                    elif action == "unresponsive":
                        self.progress("Delaying the mock health response beyond the timeout")
                        simulate("unresponsive")
                        confirm_unresponsive()
                        fault_ok = True
                        alert = self.await_alert(action, 35)
                    elif action in LIFECYCLE_TESTS:
                        self.progress("Restarting the existing target container" if action == "restart" else
                                      "Replacing the target with a new container")
                        evidence = change_lifecycle(action, self.advanced)
                        self.phase("running", lifecycle=evidence)
                        fault_ok = True
                        alert = self.await_alert(action, 45)
                    elif action in HARDWARE_TESTS:
                        self.progress("Injecting a synthetic hardware error in the mock service; hardware is not stressed")
                        simulate(action)
                        confirm_mock_generation_failure()
                        self.phase("running", generation_failure_verified=True)
                        fault_ok = True
                        alert = self.await_alert(action, 35)
        except Exception:
            # Do not expose subprocess output, credentials or response bodies.
            self.progress("The controlled action did not finish as expected")
        finally:
            if needs_recovery and not recovered:
                try:
                    self.recovering()
                    if action == "container_oom":
                        restore(self.advanced, self.progress, True)
                    elif action in LIFECYCLE_TESTS and fault_ok:
                        self.progress("Checking the restarted service without restarting again")
                        try:
                            wait_healthy(timeout=8)
                        except Exception:
                            restore(self.advanced, self.progress)
                    else:
                        restore(self.advanced, self.progress)
                    if stall_worker:
                        stall_worker.join(timeout=8)
                    self.progress("Verifying a real generation request")
                    probe_generation()
                    recovered = True
                except Exception:
                    self.progress("Automatic recovery could not be verified")
                    recovered = False
            if recovered:
                self.progress("HTTP health and generation request both verified")
                try:
                    self.history.event("Target recovery verified", "RECOVERED")
                except Exception:
                    pass
            ok = recovered and fault_ok and (action == "restore" or alert is not None)
            status = "TEST_COMPLETED" if ok else "TEST_ERROR"
            if recovered and action != "restore" and alert is None:
                message = "Target recovered; expected monitor alert not observed"
            elif recovered and not ok:
                message = "Target recovered; test not confirmed"
            elif recovered:
                message = ("Simulation cleared; service verified" if action in HARDWARE_TESTS else
                           "Container lifecycle change verified" if action in LIFECYCLE_TESTS else "Recovered")
            else:
                message = "Recovery not verified" if needs_recovery or action == "restore" else "Test not started"
            try:
                self.history.event(label, status)
            except Exception:
                pass
            finally:
                with self.lock:
                    self.last = message
                    if self.test:
                        self.test.update(
                            phase="complete" if recovered else "failed",
                            finished_at=stamp(), result=(self.test.get("result") if action == "restore" else status),
                            recovery_error=not recovered, detail=message,
                        )
                        if recovered:
                            self.test["restored_at"] = stamp()
                    self.active = None

    def shutdown(self):
        with self.lock:
            self.closing = True
            self.stop_event.set()
            worker = self.worker
        if worker:
            worker.join(timeout=120)
        return worker is None or not worker.is_alive()
