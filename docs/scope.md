
# Project Scope

## 1. Project Goal

Develop a containerized sidecar monitor that detects
operational failures in a vLLM-based service and sends
secure, structured alerts without exposing confidential data.

The solution will be developed as an academic proof of concept.

## 2. In Scope

- Mock vLLM service with relevant API endpoints and metrics.
- Independent containerized monitoring service.
- Operational failure detection and classification.
- Local processing of logs and monitoring signals.
- Structured JSON alerts with approved fields and values.
- Authenticated HTTPS webhook communication.
- Alert receiver for demonstration and testing.
- Secure configuration and secret management.
- Restricted access to monitoring resources.
- Controlled failure simulation.
- Docker Compose deployment.
- Threat modeling and security analysis.
- Unit, integration and end-to-end testing.
- Technical documentation and project demonstration.

## 3. Out of Scope

- Production deployment.
- Integration with the company's existing infrastructure.
- Real NVIDIA GPU and CUDA hardware testing.
- AI model training or development.
- Automatic service recovery and remediation.
- Frontend dashboard.
- Database integration and persistent alert history.
- Email notification implementation.
- Kubernetes deployment.
- Distributed and multi-host monitoring.
- Production-level availability guarantees.

## 4. Failure Detection Scope

| Failure Type | Validation Approach |
|---|---|
| Service Crash | Real container termination |
| Host OOM | Simulated host-level signal |
| GPU OOM | Simulated application error |
| CUDA/GPU Error | Simulated application error |
| Container Restart | Real container restart |
| Silent Stall | Controlled service stall |
| Container OOM | Real OOM event in a memory-limited test container |

Container OOM is an additional validation scenario and
must not be classified as confirmed host OOM.

## 5. Project Deliverables

| Deliverable | Description |
|---|---|
| Mock vLLM Service | Simulated AI service for development and testing. |
| Sidecar Monitor | Independent failure detection and alert generation service. |
| Alert Receiver | Endpoint for receiving authenticated HTTPS alerts. |
| Docker Configuration | Container images and Docker Compose configuration. |
| Failure Scenarios | Controlled scenarios for demonstrating failure detection. |
| Automated Tests | Tests covering functionality and security. |
| Threat Model | Identified threats, mitigations and residual risks. |
| Documentation | Setup instructions, architecture, requirements and test results. |
| Final Report | Project analysis, implementation, evaluation and conclusions. |

## 6. Project Constraints

- Limited academic project timeframe.
- No access to company infrastructure.
- No compatible NVIDIA GPU hardware.
- Only synthetic data will be used.
- Company confidentiality requirements must be respected.

## 7. Success Criteria

The proof of concept is considered successful when:

- The system can be started using Docker Compose.
- The monitor operates independently of the monitored service.
- All six required failure types can be demonstrated
  through real or simulated scenarios.
- Detected failures are classified correctly.
- Alerts follow a fixed and validated JSON schema.
- Alerts are delivered through authenticated HTTPS.
- Confidential information is excluded from external alerts.
- Security controls are tested and documented.
- Known limitations are clearly documented.

## 8. Scope Management

Changes to the project scope must be evaluated based on
project objectives, available time and technical feasibility.

Additional features will only be considered after the core
requirements have been implemented and tested.
