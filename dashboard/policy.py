"""Fixed, local configuration operations for the existing sidecar."""
import os
from dashboard.actions import docker

MIN_STALL_SECONDS = 30
MAX_STALL_SECONDS = 60

# Only exact, non-secret environment values are emitted by docker inspect.
STALL_FORMAT = "".join(
    '{{if eq . "STALL_THRESHOLD_SECONDS=' + str(n) + '"}}stall=' + str(n) + ';{{end}}'
    for n in range(MIN_STALL_SECONDS, MAX_STALL_SECONDS + 1)
)

def valid_stall(value):
    return type(value) is int and MIN_STALL_SECONDS <= value <= MAX_STALL_SECONDS

def parse_stall(value):
    fields = value.split("|", 1)
    if len(fields) != 2 or fields[0] != "true":
        return None
    choices = [item[6:] for item in fields[1].split(";") if item.startswith("stall=")]
    if len(choices) != 1 or not choices[0].isdigit():
        return None
    number = int(choices[0])
    return number if valid_stall(number) else None

def recreate_monitor(seconds, advanced):
    if not valid_stall(seconds):
        raise ValueError("Invalid stall threshold")
    cmd = ["docker", "compose", "--env-file", ".env.smtp",
           "-f", "docker-compose.yml", "-f", "docker-compose.email.yml",
           "-f", "docker-compose.dashboard.yml"]
    if advanced:
        cmd += ["-f", "docker-compose.crash-test.yml", "-f", "docker-compose.host-oom-test.yml"]
    # Fixed target, no build and no dependency changes. Do not return Docker output.
    env = dict(os.environ, STALL_THRESHOLD_SECONDS=str(seconds))
    docker(cmd + ["up", "-d", "--no-deps", "--force-recreate", "monitor"], timeout=65, env=env)
    actual = docker([
        "docker", "inspect", "sidecar-monitor", "--format",
        "{{.State.Running}}|{{range .Config.Env}}" + STALL_FORMAT + "{{end}}"
    ], timeout=5)
    if parse_stall(actual) != seconds:
        raise RuntimeError("Monitor configuration not confirmed")
    return seconds
