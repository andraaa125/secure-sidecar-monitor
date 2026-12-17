# Container and Host OOM Detection

## Detection Approach

Container OOM detection uses Docker lifecycle events and
the OOMKilled flag provided by Docker Inspect.

Exit code 137 alone is not considered sufficient evidence
of an out-of-memory event.

Overlapping Docker evidence is correlated to reduce
duplicate alerts.

Host OOM detection uses a controlled synthetic log signal.
This functionality is disabled by default.

## Alert Classification

| Failure | Severity | Detection Source |
|---|---|---|
| Container OOM | CRITICAL | DOCKER_EVENT or DOCKER_INSPECT |
| Simulated host OOM | CRITICAL | SIMULATED_HOST_EVENT |

## Controlled Testing

A real container OOM was triggered using a dedicated
Docker Compose test configuration with:

- 64 MiB memory limit.
- No additional swap.
- 0.25 CPU limit.
- Bounded memory allocation.
- Automatic restart disabled.
- Runtime verification of memory and swap limits.

Docker reported OOMKilled=true and exit code 137.

The sidecar generated a CONTAINER_OOM alert approximately
4.4 seconds after container termination.

The simulated host OOM test generated a HOST_OOM alert
without intentionally exhausting host memory.

## Security

Raw logs are processed locally and are not included
in the structured alert payload.

Log retrieval and detector history are bounded.
Unrecognized or ambiguous signals do not generate
confirmed OOM alerts.

Simulated host OOM monitoring requires explicit activation.

## Limitations

- Actual host-level OOM monitoring is not implemented.
- Host OOM detection has only been verified with synthetic signals.
- Docker evidence cannot always establish whether the underlying
  memory pressure originated from a container limit or the host.
- Detection depends on the availability and retention of Docker events.
- Event and state correlation uses a five-second tolerance.
- Bounded log retrieval may miss older or truncated signals.
- Deduplication history is not persisted across monitor restarts.

## Reference

Docker resource constraints:
https://docs.docker.com/engine/containers/resource_constraints/