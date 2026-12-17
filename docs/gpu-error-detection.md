# GPU OOM and CUDA Error Detection

## Detection Method

The sidecar retrieves application logs through the restricted
Docker API proxy and analyses them locally.

Only logs associated with the approved monitored container
are processed.

The detector distinguishes between:

| Failure | Severity | Detection Source |
|---|---|---|
| GPU_OOM | CRITICAL | APPLICATION_LOG |
| CUDA_ERROR | CRITICAL | APPLICATION_LOG |

Repeated log entries are handled using a bounded detection
history.

## Security

- Raw application logs are processed locally.
- Container identity is checked before log analysis.
- Alerts contain only predefined structured fields.
- Prompts, model outputs and confidential log content are
  excluded from alert payloads.
- Log collection and detection history have size limits.

## Validation

GPU failures are simulated using the mock vLLM service.

The following scenarios were successfully verified in Docker:

- Simulated GPU out-of-memory error.
- Simulated CUDA runtime error.

Automated tests cover error classification, unrelated logs,
duplicate entries, container identity and alert data privacy.

## Limitations

- No physical NVIDIA GPU or real CUDA workload was used.
- Detection depends on recognizable application log patterns.
- Other vLLM or CUDA versions may produce different messages.
- Log messages alone cannot independently confirm a hardware
  failure.
- Events outside the available log history may be missed.
- Duplicate detection history is not persisted across monitor
  restarts.

Real hardware validation is required before production use.