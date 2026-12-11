
# System Architecture

## 1. Architecture Overview

The system follows a containerized sidecar architecture.

The monitoring service runs independently of the monitored
vLLM service and sends structured alerts to an authorized
receiver through authenticated HTTPS communication.

The system consists of three main components and a proposed
restricted Docker API proxy.

## 2. Architecture Diagram

```mermaid
flowchart TD
    subgraph Client["Client PC - Docker Environment"]
        Mock["Mock vLLM Service"]
        Engine["Docker Engine"]
        Proxy["Restricted Docker API Proxy"]
        Monitor["Sidecar Monitor"]

        Monitor -->|"Health and metrics requests"| Mock
        Mock -->|"HTTP responses"| Monitor
        Monitor -->|"Monitoring requests"| Proxy
        Proxy <-->|"Docker API"| Engine
        Proxy -->|"Events, state and logs"| Monitor
    end

    Monitor -->|"Authenticated HTTPS POST"| Receiver["Authorized Alert Receiver"]
    Receiver -->|"Delivery response"| Monitor
```

## 3. System Components

| Component | Responsibility |
|---|---|
| Mock vLLM Service | Simulate vLLM endpoints, metrics and failure scenarios. |
| Sidecar Monitor | Collect signals, detect failures and generate alerts. |
| Docker API Proxy | Restrict access to Docker Engine operations. |
| Alert Receiver | Authenticate requests and validate incoming alerts. |

## 4. Mock vLLM Service

The mock service reproduces relevant vLLM behavior without
running an actual language model.

### API Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | /health | Return service health status. |
| GET | /metrics | Return operational metrics. |
| POST | /v1/chat/completions | Return synthetic chat responses. |

### Responsibilities

- Expose health and metrics endpoints.
- Generate synthetic inference activity.
- Simulate GPU OOM and CUDA errors.
- Support controlled silent stall scenarios.
- Generate representative application logs.

Failure simulation controls are intended for testing only.

## 5. Sidecar Monitor

The monitor runs as an independent background service
without a public inbound API.

### Internal Modules

| Module | Responsibility |
|---|---|
| main.py | Start and coordinate monitoring operations. |
| config.py | Load and validate configuration. |
| docker_monitor.py | Collect Docker events and container state. |
| health_monitor.py | Perform periodic health checks. |
| metrics_monitor.py | Collect and evaluate application metrics. |
| log_monitor.py | Identify known error signals in local logs. |
| failure_detector.py | Classify failures and avoid duplicate alerts. |
| alert_model.py | Define and validate the alert schema. |
| alert_sender.py | Deliver alerts through authenticated HTTPS. |

### Monitoring Flow

```mermaid
flowchart TD
    A["Collect monitoring signals"] --> B["Evaluate signals"]
    B --> C{"Failure detected?"}
    C -->|No| A
    C -->|Yes| D["Classify failure"]
    D --> E{"Duplicate incident?"}
    E -->|Yes| A
    E -->|No| F["Create structured alert"]
    F --> G["Validate alert"]
    G --> H["Send authenticated HTTPS request"]
    H --> I["Handle delivery result"]
    I --> A
```

The implementation must allow monitoring to continue
during temporary alert delivery failures.

## 6. Failure Detection Architecture

| Failure Type | Signal Source | Detection Method |
|---|---|---|
| Service Crash | Docker Events and Inspect | Unexpected process termination |
| Host OOM | Simulated host-level signal | Host OOM signal classification |
| GPU OOM | Application logs | GPU memory error pattern |
| CUDA/GPU Error | Application logs | Known CUDA error pattern |
| Container Restart | Docker Events and Inspect | Lifecycle changes and restart count |
| Silent Stall | Health and metrics | Missing expected progress or persistent unresponsiveness |
| Container OOM | Docker Events and Inspect | OOM event or OOMKilled state |

Container OOM and host OOM are treated as separate conditions.

Related signals must be correlated to avoid generating
multiple alerts for the same incident.

GPU and host OOM detection will be evaluated using
representative simulated signals.

## 7. Alert Architecture

Alerts are created from predefined fields and approved values.

### Proposed Alert Schema

| Field | Type | Purpose |
|---|---|---|
| schema_version | String | Identify the alert schema version. |
| alert_id | UUID | Identify the alert uniquely. |
| timestamp | UTC datetime | Record the detection time. |
| service_id | String | Identify the monitored service. |
| failure_type | Enum | Identify the failure category. |
| severity | Enum | Indicate the severity level. |
| detection_source | Enum | Identify the detection mechanism. |

### Example Alert

```json
{
  "schema_version": "1.0",
  "alert_id": "550e8400-e29b-41d4-a716-446655440000",
  "timestamp": "2026-12-06T18:00:00Z",
  "service_id": "mock-vllm",
  "failure_type": "GPU_OOM",
  "severity": "CRITICAL",
  "detection_source": "APPLICATION_LOG"
}
```

The schema must reject unknown fields and unauthorized values.

Service identifiers must be predefined and must not expose
client names, hostnames or other confidential information.

Raw logs, prompts, model responses and credentials must
never be included in alerts.

## 8. Alert Receiver

The receiver exposes an HTTPS endpoint for receiving alerts.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | /alerts | Receive and validate authenticated alerts. |

### Responsibilities

- Authenticate incoming requests using a bearer token.
- Validate the alert schema.
- Reject unauthorized or invalid requests.
- Accept valid alerts.
- Return an appropriate HTTP status code.
- Handle repeated alert IDs during retry attempts.

The receiver is a demonstration component and does not
require a frontend or database.

## 9. Communication Architecture

| Source | Destination | Protocol | Purpose |
|---|---|---|---|
| Monitor | Mock vLLM | Internal HTTP | Health and metrics collection |
| Monitor | Docker API Proxy | Restricted internal HTTP API | Container monitoring |
| Docker API Proxy | Docker Engine | Unix socket | Docker information access |
| Monitor | Alert Receiver | HTTPS | Secure alert delivery |

The monitor initiates all external communication.

HTTP responses to outbound requests do not require a public
inbound interface on the monitor.

## 10. Network Architecture

| Network | Connected Components | Purpose |
|---|---|---|
| monitoring-network | Monitor and Mock vLLM | Internal application monitoring |
| docker-api-network | Monitor and Docker API Proxy | Restricted Docker API communication |
| alert-network | Monitor and local test receiver | Local alert delivery testing |

The Docker API proxy must not be exposed through a
published host port.

The monitor must not expose inbound ports.

External alert delivery requires an outbound network route
to the configured HTTPS receiver.

Network isolation and outbound destination restrictions
will be evaluated during security testing.

## 11. Security Architecture

- Process monitoring signals locally.
- Restrict Docker API operations and resource access.
- Avoid direct Docker socket access from the monitor.
- Run containers with minimum required privileges.
- Use non-root users where possible.
- Validate alert fields and values before transmission.
- Use HTTPS with TLS certificate validation.
- Authenticate alert requests using a bearer token.
- Store secrets outside source code and version control.
- Restrict alert delivery to an authorized destination.
- Disable unauthorized HTTP redirects.
- Avoid logging confidential information.

A Docker API proxy reduces API exposure but does not
automatically guarantee container-level isolation.

The selected proxy and its permissions must be evaluated
during threat modeling.

## 12. Configuration

| Setting | Initial Value |
|---|---|
| MONITORED_SERVICE_ID | mock-vllm |
| MONITORED_CONTAINER_NAME | Configured container name |
| VLLM_BASE_URL | http://mock-vllm:8000 |
| MONITOR_INTERVAL_SECONDS | 5 |
| STALL_THRESHOLD_SECONDS | 30 |
| HTTP_TIMEOUT_SECONDS | 3 |
| ALERT_WEBHOOK_URL | Configured HTTPS endpoint |
| ALERT_AUTH_TOKEN | Secret configuration |
| ALERT_MAX_ATTEMPTS | 3 |
| TLS_CA_CERT_PATH | Configured CA certificate path |

Configuration values are preliminary and will be adjusted
during implementation and testing.

Secrets must not be included in the example configuration.

## 13. Reliability and Error Handling

- Continue monitoring during temporary network failures.
- Use bounded timeouts and retry attempts.
- Reconnect to Docker event streams after interruptions.
- Recheck container state after reconnecting.
- Prevent repeated alerts for the same incident.
- Use the same alert ID when retrying delivery.
- Limit memory consumption for pending alerts.
- Handle unavailable or invalid metrics safely.
- Reset relevant monitoring state after service restarts.

Persistent alert storage and guaranteed delivery are
outside the scope of the PoC.

## 14. Deployment Architecture

The components will be packaged as Linux containers
and managed using Docker Compose.

The local development environment consists of:

- Mock vLLM container.
- Sidecar monitor container.
- Alert receiver container.
- Proposed restricted Docker API proxy container.

The local receiver will support HTTPS testing using
a trusted development certificate.

External receiver deployment will be evaluated separately.

## 15. Project Structure

    secure-sidecar-monitor/
    |-- mock-vllm/
    |   |-- main.py
    |   |-- metrics.py
    |   |-- failure_simulator.py
    |   |-- requirements.txt
    |   `-- Dockerfile
    |-- monitor/
    |   |-- main.py
    |   |-- config.py
    |   |-- docker_monitor.py
    |   |-- health_monitor.py
    |   |-- metrics_monitor.py
    |   |-- log_monitor.py
    |   |-- failure_detector.py
    |   |-- alert_model.py
    |   |-- alert_sender.py
    |   |-- requirements.txt
    |   `-- Dockerfile
    |-- alert-receiver/
    |   |-- main.py
    |   |-- auth.py
    |   |-- alert_model.py
    |   |-- requirements.txt
    |   `-- Dockerfile
    |-- tests/
    |   |-- unit/
    |   |-- integration/
    |   `-- e2e/
    |-- docs/
    |-- docker-compose.yml
    |-- .env.example
    |-- .gitignore
    `-- README.md

The structure may be adjusted during implementation.

## 16. Architecture Limitations

- No real NVIDIA GPU testing.
- Host OOM and GPU failures require simulation.
- The monitor depends on the availability of the host
  and Docker runtime.
- Silent stall detection may produce false positives.
- Alert delivery depends on network and receiver availability.
- Docker API access introduces additional security risks.
- Pending alerts may be lost if the monitor stops.
- Production readiness is outside the project scope.

## Structured Alert Schema

The monitor generates alerts using a fixed JSON schema.

| Field | Type | Constraint |
|---|---|---|
| schema_version | String | Must be 1.0 |
| alert_id | UUID | Version 4 |
| timestamp | Datetime | UTC |
| service_id | Enum | Approved service identifier |
| failure_type | Enum | Approved failure classification |
| severity | Enum | WARNING or CRITICAL |
| detection_source | Enum | Approved detection source |

All fields are mandatory. Unexpected fields are rejected.

The alert model uses strict Pydantic validation and predefined
enumerations defined in monitor/alert_types.py.

Raw logs, prompts, model outputs, stack traces, credentials
and arbitrary error messages are not included in alerts.

The current approved service identifier is mock-vllm.

Alerts are currently generated locally. Authenticated HTTPS
delivery will be implemented in the next development phase.