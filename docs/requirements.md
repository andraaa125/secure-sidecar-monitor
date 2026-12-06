
# Project Requirements

## 1. Introduction

This document describes the requirements for the Secure Sidecar
Monitor for vLLM Services proof of concept (PoC).

## 2. Problem Overview

Locally hosted AI services can experience operational failures
that affect their availability.

The goal is to detect these failures and notify an authorized
recipient without exposing confidential client data.

## 3. Project Objectives

- Monitor a locally hosted vLLM service.
- Detect and classify operational failures.
- Generate structured alerts.
- Send alerts through a secure outbound communication channel.
- Protect confidential information.
- Provide a containerized monitoring solution.
- Identify relevant security risks through threat modeling.
- Demonstrate the solution through controlled failure scenarios.

## 4. Operational Failure Types

| ID | Failure Type | Description |
|---|---|---|
| FT-01 | Service Crash | The service stops unexpectedly. |
| FT-02 | Host OOM | The host system runs out of available memory. |
| FT-03 | GPU OOM | The GPU runs out of available memory. |
| FT-04 | CUDA/GPU Error | An error occurs during GPU operations. |
| FT-05 | Container Restart | The monitored container restarts. |
| FT-06 | Silent Stall | The service is running but becomes unresponsive or stops making progress. |

## 5. Functional Requirements

| ID | Requirement | Description |
|---|---|---|
| FR-01 | Service Monitoring | Continuously monitor the operational state of the service. |
| FR-02 | Crash Detection | Detect unexpected service termination. |
| FR-03 | Host OOM Detection | Detect observable or simulated host out-of-memory events. |
| FR-04 | GPU OOM Detection | Detect GPU out-of-memory signals. |
| FR-05 | CUDA/GPU Error Detection | Detect CUDA and GPU-related errors. |
| FR-06 | Container Restart Detection | Detect container restarts. |
| FR-07 | Silent Stall Detection | Detect when the service becomes unresponsive or stops making expected progress. |
| FR-08 | Failure Classification | Classify failures into predefined categories. |
| FR-09 | Structured Alerts | Generate alerts using a fixed data structure. |
| FR-10 | Alert Data Filtering | Include only approved operational information in alerts. |
| FR-11 | Secure Alert Delivery | Send alerts securely to an authorized recipient. |
| FR-12 | Mock vLLM Service | Provide a mock service that reproduces relevant vLLM interfaces and signals. |
| FR-13 | Failure Simulation | Support controlled failure scenarios for testing. |

## 6. Non-Functional Requirements

| ID | Requirement | Description |
|---|---|---|
| NFR-01 | Performance | Detect failures within a reasonable and configurable time. |
| NFR-02 | Resource Efficiency | Minimize CPU and memory consumption. |
| NFR-03 | Reliability | Provide consistent failure detection and minimize false alerts. |
| NFR-04 | Fault Tolerance | Handle temporary errors and connection failures without crashing. |
| NFR-05 | Independence | Continue monitoring when the monitored service fails, provided the host and Docker remain operational. |
| NFR-06 | Maintainability | Use a clear and modular code structure. |
| NFR-07 | Configurability | Allow settings to be changed without modifying the source code. |
| NFR-08 | Portability | Support compatible Linux-based Docker environments. |
| NFR-09 | Testability | Support unit, integration and end-to-end testing. |
| NFR-10 | Reproducibility | Allow the development and testing environment to be recreated. |
| NFR-11 | Deployability | Support deployment using Docker Compose. |
| NFR-12 | Documentation | Provide clear setup, architecture, security and testing documentation. |

### Initial Performance Targets

| Metric | Target |
|---|---|
| Monitoring interval | 5 seconds |
| Detection time for observable non-stall failures | Maximum 15 seconds |
| Silent stall threshold | 30 seconds without expected progress |
| Monitor memory usage | Maximum 128 MB during normal operation |

These are initial PoC targets and may be adjusted based on
implementation and testing results.

Normal idle periods must not be classified as silent stalls.

## 7. Security and Confidentiality Requirements

| ID | Requirement | Description |
|---|---|---|
| SR-01 | Data Confidentiality | Never transmit raw logs, prompts, model outputs or confidential client data. |
| SR-02 | Data Minimization | Include only predefined and approved fields and values in alerts. |
| SR-03 | Secure Communication | Use HTTPS with TLS and certificate validation. |
| SR-04 | Authentication | Authenticate the sender before accepting alerts. |
| SR-05 | Outbound-Only Communication | Do not expose an external inbound interface on the monitor. |
| SR-06 | Authorized Destination | Send alerts only to a predefined and authorized recipient. |
| SR-07 | Secret Management | Keep credentials and tokens outside source code, version control, alerts and logs. |
| SR-08 | Least Privilege | Use only the permissions required for monitoring. |
| SR-09 | Secure Error Handling | Handle errors without exposing sensitive information. |

## 8. Constraints and Assumptions

### Constraints

- The solution is an academic proof of concept, not a
  production-ready system.
- Access to the company's infrastructure is not available.
- Compatible NVIDIA GPU hardware is not available.
- GPU and CUDA-related failures will be simulated.
- Host OOM events will be simulated where real testing
  cannot be performed safely.
- Only synthetic data will be used for development and testing.
- Company confidentiality requirements must be respected.
- Development must be completed within the project timeframe.

### Assumptions

- The monitored service runs in a Docker container.
- The monitor runs in a separate container.
- The mock service reproduces relevant vLLM behavior.
- An authorized HTTPS alert receiver is available.
- The host and Docker remain operational during monitored
  service failures.
- Network connectivity is available for external alert delivery.

Simulated failures do not represent validation against real
NVIDIA hardware or a production vLLM deployment.

Container OOM and host OOM events must be distinguished.

## 9. Requirements Traceability

Requirement IDs will be used to connect requirements with
implementation and test cases.

A traceability matrix will be created during development
and testing to track requirement coverage, test results
and limitations.
