
# Technical Research

## 1. vLLM Architecture and API Endpoints

vLLM is an open-source inference engine for running and
serving large language models through an HTTP API.

### Relevant API Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | /health | Check service health. |
| GET | /metrics | Retrieve operational metrics. |
| POST | /v1/chat/completions | Submit chat completion requests. |

### Relevant Metrics

| Metric | Purpose |
|---|---|
| vllm:num_requests_running | Track active requests. |
| vllm:num_requests_waiting | Track queued requests. |
| vllm:generation_tokens_total | Track generation progress. |
| vllm:request_success_total | Track completed requests. |

### Project Approach

- Use a mock vLLM service for development and testing.
- Reproduce relevant API endpoints and metrics.
- Use health checks to monitor service availability.
- Use metrics to identify potential stalls.
- Use synthetic prompts and responses for testing.

Metric availability and behavior may vary between vLLM versions.

## 2. Docker Sidecar Architecture

The sidecar pattern uses a separate container to provide
additional functionality to the main application.

### Benefits

- Independent monitoring.
- No changes to the original vLLM application.
- Separate resource and permission configuration.
- Independent development and testing.

### Project Approach

- Run the mock vLLM service and monitor in separate containers.
- Manage containers using Docker Compose.
- Use Docker networking for local communication.
- Access the monitored service using its service name.
- Avoid exposing inbound ports on the monitor.

Both containers depend on the same host and Docker runtime.
A complete host or Docker failure may prevent alert delivery.

## 3. Container Monitoring Mechanisms

| Mechanism | Purpose |
|---|---|
| Docker Events | Detect container lifecycle and OOM events. |
| Docker Inspect | Check container state, exit codes and restart count. |
| Docker Logs | Identify application and GPU-related error signals. |
| Docker Stats | Observe CPU and memory usage. |
| HTTP Health Checks | Check service availability. |
| Application Metrics | Monitor service activity and progress. |

### Proposed Detection Methods

| Failure Type | Detection Method |
|---|---|
| Service Crash | Docker Events and Inspect |
| Host OOM | Host-level signals or simulation |
| GPU OOM | Local log analysis |
| CUDA/GPU Error | Local log analysis |
| Container Restart | Docker Events and Inspect |
| Silent Stall | Health checks and application metrics |

### Docker API Access

| Approach | Advantage | Limitation |
|---|---|---|
| Direct Docker Socket | Simple access | Excessive permissions |
| Restricted Socket Proxy | Restricted API operations | Additional component |
| HTTP Monitoring Only | No Docker API access | Limited failure detection |

### Project Approach

- Combine Docker monitoring with health checks and metrics.
- Process logs and operational signals locally.
- Restrict access to the Docker API.
- Distinguish unexpected crashes from intentional shutdowns.
- Use Docker Stats for resource measurements.

A read-only Docker socket mount does not guarantee
read-only API access. A socket proxy must also be evaluated
for access to unrelated containers and sensitive information.

The final access method will be selected during architecture
design and threat modeling.

## 4. Host and Container OOM Events

An Out-of-Memory (OOM) event occurs when available memory
is insufficient for an operation or process.

### OOM Types

| Type | Description | Detection Signal |
|---|---|---|
| Host OOM | The host system experiences memory exhaustion. | Operating system or kernel events |
| Container OOM | A container exceeds its available memory allocation. | Docker OOM events and OOMKilled state |
| GPU OOM | An operation cannot allocate sufficient GPU memory. | Application errors and logs |

### Project Approach

- Use Docker Events and Inspect to detect container OOM events.
- Use a memory-limited test container for controlled OOM testing.
- Simulate host OOM signals instead of exhausting host memory.
- Keep host OOM and container OOM classifications separate.

Exit code 137 alone is not sufficient evidence of an OOM event.

Docker Desktop runs Linux containers inside a Linux environment
on Windows. Container and Linux VM memory events must not be
automatically interpreted as Windows host OOM events.

## 5. GPU OOM and CUDA Errors

CUDA is NVIDIA's platform for GPU-accelerated computing.

GPU-related failures can affect model inference and service
availability.

### Relevant Error Types

| Error Type | Example Signal |
|---|---|
| GPU OOM | CUDA out of memory |
| CUDA Error | CUDA error: illegal memory access |
| GPU Availability Error | CUDA device unavailable |
| GPU Runtime Error | CUDA initialization error |

### Detection Approach

- Analyze relevant application logs locally.
- Match known error patterns.
- Classify GPU OOM separately from other CUDA errors.
- Generate alerts using predefined failure categories.
- Never include original log messages in external alerts.

### Project Approach

GPU-related failures will be simulated using the mock vLLM
service because compatible NVIDIA hardware is not available.

The simulation will reproduce representative error signals
without performing actual GPU operations.

## 6. Silent Stall Detection

A silent stall occurs when a service remains running but
becomes unresponsive or stops making expected progress.

### Detection Methods

| Method | Purpose | Limitation |
|---|---|---|
| Health Checks | Detect unavailable or unresponsive services. | May not detect internal processing stalls. |
| Request Timeout | Detect requests that take too long. | Slow requests may cause false alerts. |
| Metrics Monitoring | Detect a lack of expected processing progress. | Requires reliable application metrics. |

### Project Approach

- Perform periodic health checks with request timeouts.
- Monitor active requests and generation progress.
- Detect periods without expected progress.
- Use configurable detection thresholds.
- Avoid classifying normal idle periods as failures.
- Account for metric counter resets after service restarts.

### Initial Configuration

| Setting | Initial Value |
|---|---|
| Monitoring interval | 5 seconds |
| Silent stall threshold | 30 seconds |

A lack of progress while requests are active indicates
a potential stall, but does not always confirm one.

The thresholds will be evaluated during controlled testing.

## 7. Secure Outbound Alert Delivery

Alerts must be delivered to an authorized recipient without
exposing confidential information.

### Communication Options

| Method | Advantages | Limitations |
|---|---|---|
| SMTP over TLS | Direct email notifications. | Requires mail server configuration and credentials. |
| HTTPS Webhook | Structured JSON delivery and easy integration testing. | Requires an available HTTPS receiver. |

### Authentication Options

| Method | Description |
|---|---|
| Bearer Token | Authenticate requests using a secret token. |
| HMAC Signature | Verify request authenticity and integrity using a shared secret. |
| Mutual TLS | Authenticate both client and server using certificates. |

### Project Approach

An authenticated HTTPS webhook with a bearer token is the
preferred approach for the PoC because it is relatively
simple to implement and test.

- Send alerts as structured JSON using HTTP POST.
- Use HTTPS with TLS certificate validation.
- Authenticate the monitor using a secret bearer token.
- Store credentials outside the source code.
- Send alerts only to a predefined authorized destination.
- Reject insecure URLs and unauthorized redirects.
- Use request timeouts and limited retry attempts.
- Do not expose an inbound interface on the monitor.

A bearer token must be protected because anyone who obtains
the token may be able to use it.

### Alert Data Protection

Alerts will be constructed using a fixed schema and approved
fields and values.

Raw logs, prompts, model responses, credentials and confidential
client information must not be included.

The final alert schema and authentication configuration will
be defined during system design.

## 8. Research Summary

| Area | Proposed Approach |
|---|---|
| vLLM Environment | Mock vLLM service |
| Architecture | Separate Docker containers |
| Deployment | Docker Compose |
| Container Monitoring | Docker Events and Inspect |
| Application Monitoring | Health checks and metrics |
| GPU Error Detection | Local log pattern matching |
| Container OOM Testing | Memory-limited test container |
| Host OOM Testing | Simulated host-level signals |
| GPU Failure Testing | Simulated GPU error signals |
| Silent Stall Detection | Health checks and progress monitoring |
| Alert Format | Fixed JSON schema |
| Alert Delivery | Authenticated HTTPS webhook |
| Authentication | Bearer token |
| Data Protection | Approved fields and values only |
| Docker API Security | Restricted access, subject to further evaluation |

These findings will guide the system architecture,
technology selection, threat modeling and implementation.

The proposed mechanisms have not yet been validated through
implementation or testing.

## 9. References

### vLLM

- vLLM Online Serving:
  https://docs.vllm.ai/en/stable/serving/online_serving/

- vLLM Production Metrics:
  https://docs.vllm.ai/en/stable/usage/metrics/

- vLLM Metrics Design:
  https://docs.vllm.ai/en/stable/design/metrics/

### Docker

- Docker Compose Networking:
  https://docs.docker.com/compose/how-tos/networking/

- Docker Network Configuration:
  https://docs.docker.com/reference/compose-file/networks/

- Docker Events:
  https://docs.docker.com/reference/cli/docker/system/events/

- Docker Inspect:
  https://docs.docker.com/reference/cli/docker/inspect/

- Docker Stats:
  https://docs.docker.com/reference/cli/docker/container/stats/

- Docker Engine Security:
  https://docs.docker.com/engine/security/

- Docker Resource Constraints:
  https://docs.docker.com/engine/containers/resource_constraints/

### GPU and CUDA

- NVIDIA CUDA Documentation:
  https://docs.nvidia.com/cuda/

- PyTorch CUDA Documentation:
  https://docs.pytorch.org/docs/stable/cuda.html

- PyTorch Frequently Asked Questions:
  https://docs.pytorch.org/docs/stable/notes/faq.html

### Secure Communication

- RFC 6750 - Bearer Token Usage:
  https://www.rfc-editor.org/rfc/rfc6750.html

- RFC 8446 - TLS 1.3:
  https://www.rfc-editor.org/rfc/rfc8446.html

- OWASP REST Security Cheat Sheet:
  https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html
