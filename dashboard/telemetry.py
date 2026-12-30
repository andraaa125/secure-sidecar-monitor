"""Local-only live diagnostics. Fixed read-only Docker commands and numeric metrics."""
import json
import math
import re
import time
from collections import deque
from datetime import datetime, timezone
from threading import Event, Lock, Thread

import httpx
from dashboard.actions import docker

TARGET = "mock-vllm"
MONITOR = "sidecar-monitor"
LOCAL_MODEL = "sidecar-local-model"
MIB = 1024 * 1024
OOM_LIMIT = 64 * MIB
INSPECT = "{{.Id}}|{{.State.Status}}|{{.State.OOMKilled}}|{{.State.ExitCode}}|{{.HostConfig.Memory}}|{{.RestartCount}}|{{.State.StartedAt}}"
ID = re.compile(r"[0-9a-f]{64}")
SAMPLE = re.compile(r"^(\S+) CGROUP_SAMPLE used=(\d{1,12}) limit=(\d{1,12})$")
METRICS = {
    "vllm:num_requests_running": "running",
    "vllm:num_requests_waiting": "waiting",
    "vllm:generation_tokens_total": "tokens",
    "vllm:request_success_total": "completed",
}


def stamp():
    return datetime.now(timezone.utc).isoformat()


def parse_inspect(raw):
    fields = raw.strip().split("|")
    identifier, status, oom, exit_code, cap, restarts = fields[:6]
    if len(fields) not in (6, 7):
        raise ValueError("Invalid container state")
    started_at = fields[6] if len(fields) == 7 else None
    if started_at and not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z", started_at):
        raise ValueError("Invalid container start time")
    if not ID.fullmatch(identifier) or status not in {
        "created", "running", "paused", "restarting", "removing", "exited", "dead"
    } or oom not in {"true", "false"}:
        raise ValueError("Invalid container state")
    return {"id": identifier, "status": status, "oom_killed": oom == "true",
            "exit_code": int(exit_code), "limit_bytes": int(cap), "restarts": int(restarts), "started_at": started_at}


def bytes_value(raw):
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(B|kB|KB|MB|GB|TB|KiB|MiB|GiB|TiB)\s*", raw)
    if not match:
        raise ValueError("Invalid size")
    units = {"B": 1, "kB": 1000, "KB": 1000, "MB": 1000**2, "GB": 1000**3,
             "TB": 1000**4, "KiB": 1024, "MiB": MIB, "GiB": 1024**3, "TiB": 1024**4}
    value = float(match[1]) * units[match[2]]
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid size")
    return round(value)


def parse_stats(raw, identifiers):
    result = {}
    for line in raw.splitlines():
        try:
            row = json.loads(line)
            identifier = row["ID"]
            if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{12,64}", identifier):
                continue
            matches = [name for name, state in identifiers.items()
                       if state and state["status"] == "running" and state["id"].startswith(identifier)]
            if len(matches) != 1:
                continue
            name = matches[0]
            used, reported_limit = map(bytes_value, row["MemUsage"].split("/"))
            if not reported_limit:
                continue
            cpu = float(row["CPUPerc"].removesuffix("%"))
            if not math.isfinite(cpu) or cpu < 0:
                continue
            configured_limit = identifiers[name]["limit_bytes"]
            result[name] = {"memory_bytes": used, "limit_bytes": configured_limit or None,
                            "memory_pct": round(used / configured_limit * 100, 2) if configured_limit else None,
                            "cpu_pct": round(cpu, 2)}
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    return result


def parse_oom_samples(raw):
    result = []
    for line in raw.splitlines():
        match = SAMPLE.fullmatch(line)
        if not match:
            continue
        try:
            t = datetime.fromisoformat(match[1].replace("Z", "+00:00"))
            used, limit = int(match[2]), int(match[3])
            if t.tzinfo is None or limit != OOM_LIMIT or not 0 <= used <= limit * 2:
                continue
            result.append({"t": t.isoformat(), "used_bytes": used,
                           "limit_bytes": limit, "pct": round(used / limit * 100, 2)})
        except (ValueError, OverflowError):
            continue
    return result[-100:]


def parse_metrics(text):
    result = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2 or parts[0] not in METRICS:
            continue
        try:
            value = float(parts[1])
            if math.isfinite(value) and 0 <= value <= 1e15:
                result[METRICS[parts[0]]] = value
        except ValueError:
            pass
    return result if all(k in result for k in METRICS.values()) else None


def read_metrics():
    # Allowlist only four numeric metrics. Never store raw response or prompt content.
    try:
        deadline = time.monotonic() + 2.5
        with httpx.Client(timeout=1.5, trust_env=False, follow_redirects=False) as client:
            with client.stream("GET", "http://127.0.0.1:8000/metrics") as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    if len(chunk) > 65536 - len(data) or time.monotonic() > deadline:
                        return None
                    data.extend(chunk)
                return parse_metrics(data.decode("utf-8"))
    except (httpx.HTTPError, UnicodeError, OSError):
        return None


def read_health():
    """A direct local heartbeat, independent of the sidecar's five-second probe."""
    start = time.monotonic()
    try:
        with httpx.Client(timeout=0.8, trust_env=False, follow_redirects=False) as http:
            response = http.get("http://127.0.0.1:8000/health")
        return {"t": stamp(), "code": response.status_code,
                "latency_ms": round((time.monotonic() - start) * 1000), "state": "response"}
    except httpx.TimeoutException:
        return {"t": stamp(), "code": None, "latency_ms": None, "state": "timeout"}
    except (httpx.HTTPError, OSError):
        return {"t": stamp(), "code": None, "latency_ms": None, "state": "unreachable"}


class Telemetry:
    def __init__(self, runner=docker, metrics_reader=read_metrics, local_ai=False):
        self.runner = runner
        self.metrics_reader = metrics_reader
        self.local_ai = local_ai
        self.stop_event = Event()
        self.lock = Lock()
        self.points = deque(maxlen=180)
        self.heartbeats = deque(maxlen=360)
        self.metric_points = deque(maxlen=360)
        self.metric_thread = Thread(target=self.run_metrics, name="local-inference-metrics", daemon=True)
        self.heartbeat_thread = Thread(target=self.run_heartbeat, name="local-heartbeat", daemon=True)
        self.oom_thread = Thread(target=self.run_oom_samples, name="local-oom-samples", daemon=True)
        self.oom = None
        self.thread = Thread(target=self.run, name="local-telemetry", daemon=True)

    def start(self):
        self.thread.start()
        self.heartbeat_thread.start()
        self.oom_thread.start()
        self.metric_thread.start()

    def shutdown(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=20)
        if self.metric_thread.is_alive():
            self.metric_thread.join(timeout=5)
        if self.heartbeat_thread.is_alive():
            self.heartbeat_thread.join(timeout=3)
        if self.oom_thread.is_alive():
            self.oom_thread.join(timeout=5)

    def start_oom(self, identifier):
        if not ID.fullmatch(identifier):
            return
        with self.lock:
            self.oom = {"id": identifier, "started_at": stamp(), "samples": [], "confirmed": False,
                        "exit_code": None, "observed_at": None, "limit_bytes": OOM_LIMIT}

    def collect_oom(self, identifier):
        if not ID.fullmatch(identifier):
            return
        try:
            raw = self.runner(["docker", "logs", "--timestamps", "--tail", "240", identifier], timeout=4)
            samples = parse_oom_samples(raw)
        except Exception:
            return
        with self.lock:
            if self.oom and self.oom["id"] == identifier and len(samples) >= len(self.oom["samples"]):
                self.oom["samples"] = samples

    def confirm_oom(self, identifier, exit_code):
        # Called only after Docker inspect explicitly observed Running=false, OOMKilled=true.
        if not ID.fullmatch(identifier):
            return
        with self.lock:
            if self.oom and self.oom["id"] == identifier:
                self.oom.update(confirmed=True, exit_code=exit_code, observed_at=stamp())
        self.collect_oom(identifier)

    def inspect(self, name):
        try:
            return parse_inspect(self.runner(["docker", "inspect", "--format", INSPECT, name], timeout=4))
        except Exception:
            return None

    def collect(self):
        names = (TARGET, MONITOR, LOCAL_MODEL) if self.local_ai else (TARGET, MONITOR)
        states = {name: self.inspect(name) for name in names}
        ids = [state["id"] for state in states.values() if state and state["status"] == "running"]
        stats = {}
        if ids and not self.stop_event.is_set():
            try:
                raw = self.runner(["docker", "stats", "--no-stream", "--format", "{{json .}}", *ids], timeout=6)
                stats = parse_stats(raw, states)
            except Exception:
                pass
        target = states[TARGET]
        with self.lock:
            oom_id = self.oom["id"] if self.oom and not self.oom["confirmed"] else None
        if target and target["id"] == oom_id and not self.stop_event.is_set() and not self.oom_thread.is_alive():
            self.collect_oom(oom_id)
        metrics = None
        if target and target["status"] == "running" and not self.stop_event.is_set() and not self.metric_thread.is_alive():
            try:
                metrics = self.metrics_reader()
            except Exception:
                pass
        point = {"t": stamp(), "target": target, "monitor": states[MONITOR],
                 "target_stats": stats.get(TARGET), "monitor_stats": stats.get(MONITOR),
                 "local_model": states.get(LOCAL_MODEL), "local_model_stats": stats.get(LOCAL_MODEL),
                 "metrics": metrics}
        with self.lock:
            self.points.append(point)

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.collect()
            except Exception:
                # A failed sample is a gap, never fictitious zero or stale healthy data.
                with self.lock:
                    self.points.append({"t": stamp(), "target": None, "monitor": None,
                                        "target_stats": None, "monitor_stats": None, "metrics": None})
            self.stop_event.wait(1)

    def run_oom_samples(self):
        # During the allocator test, fetch the measured cgroup samples independently
        # of the slower Docker stats call. No extra activity outside the test.
        while not self.stop_event.is_set():
            start = time.monotonic()
            with self.lock:
                identifier = self.oom["id"] if self.oom and not self.oom["confirmed"] else None
            if identifier:
                self.collect_oom(identifier)
            self.stop_event.wait(max(0.1, 1 - (time.monotonic() - start)))

    def collect_metrics(self):
        # The fixed local metrics endpoint is sampled independently of stats.
        # Associate observations only with a recent known target identity.
        with self.lock:
            before = self.points[-1] if self.points else None
        target = before.get("target") if before else None
        metrics = None
        if target and target["status"] == "running":
            try:
                if (datetime.now(timezone.utc) - datetime.fromisoformat(before["t"])).total_seconds() <= 15:
                    metrics = self.metrics_reader()
            except Exception:
                pass
        with self.lock:
            after = self.points[-1] if self.points else None
            current = after.get("target") if after else None
            if not target or not current or target["id"] != current["id"] or target.get("started_at") != current.get("started_at") or current["status"] != "running":
                target = None
                metrics = None
            self.metric_points.append({"t": stamp(), "target": target, "metrics": metrics})

    def run_metrics(self):
        while not self.stop_event.is_set():
            start = time.monotonic()
            self.collect_metrics()
            self.stop_event.wait(max(0.1, 1 - (time.monotonic() - start)))

    def run_heartbeat(self):
        while not self.stop_event.is_set():
            start = time.monotonic()
            try:
                point = read_health()
            except Exception:
                point = {"t": stamp(), "code": None, "latency_ms": None, "state": "unknown"}
            with self.lock:
                self.heartbeats.append(point)
            self.stop_event.wait(max(0.1, 1 - (time.monotonic() - start)))

    def baseline(self):
        with self.lock:
            if not self.points or not self.points[-1]["target"]:
                return None
            point = self.points[-1]
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(point["t"])).total_seconds()
            return {"t": point["t"], **point["target"]} if 0 <= age < 15 else None

    def snapshot(self):
        with self.lock:
            return {"points": list(self.points), "heartbeats": list(self.heartbeats),
                    "metric_points": list(self.metric_points),
                    "oom": ({**self.oom, "samples": list(self.oom["samples"])} if self.oom else None)}
