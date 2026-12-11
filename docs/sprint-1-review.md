# Sprint 1 Review and Retrospective

## 1. Sprint Goal

Establish the technical foundation of the secure sidecar
monitor, implement a simulated vLLM service, develop
initial monitoring and failure detection capabilities,
and validate structured alert generation.

## 2. Sprint Review

The initial technical foundation was implemented.

Completed work includes:

- Project requirements and scope definition.
- Technical research and technology selection.
- System architecture and STRIDE threat modelling.
- Mock vLLM service implementation.
- Health and operational metrics endpoints.
- Controlled failure simulation.
- Docker containerization and networking.
- Configurable background monitoring service.
- HTTP health monitoring.
- Basic failure classification and deduplication.
- Strict structured alert validation.
- Automated unit, API and integration testing.

## 3. Implemented Functionality

The monitor runs independently of the monitored service
and periodically checks its HTTP health endpoint.

The following failure types can currently be detected:

- SERVICE_UNAVAILABLE
- SERVICE_UNRESPONSIVE
- SERVICE_UNREACHABLE

Detected failures generate structured JSON alerts.
Repeated observations of the same active failure
do not generate duplicate alerts.

The monitor remains operational when the target service
becomes unavailable and detects subsequent recovery.

## 4. Planned and Actual Progress

The initial monitoring functionality and structured
alert model were implemented as planned.

The complete automated test suite was executed
on 11 December 2026.

| Metric | Actual result |
|---|---|
| Automated tests | 80 |
| Passed tests | 80 |
| Failed tests | 0 |
| Full test execution time | 50.29 seconds |
| Application containers | 2 |

The initial implementation was demonstrated through
manual Docker-based testing and automated integration tests.

Advanced failure detection and secure alert delivery
remain part of the next development phase.

## 5. Technical Challenges and Limitations

- No access to the company's client infrastructure.
- No NVIDIA GPU available in the development environment.
- GPU and host OOM conditions are simulated.
- Docker startup timing can temporarily affect connectivity.
- HTTP failures alone cannot confirm a service crash.
- Docker lifecycle monitoring is not yet implemented.
- Alerts are generated locally but are not yet transmitted.
- Duplicate suppression currently uses in-memory state.
- A dependency-related DeprecationWarning was observed
  during automated testing.

## 6. Sprint Retrospective

### What Went Well

- Incremental implementation of application components.
- Separation of monitoring and failure classification.
- Reproducible failure simulation.
- Independent container execution.
- Strict validation of structured alerts.
- Successful automated regression testing.
- Small, focused Git commits.

### What Could Be Improved

- Introduce automated tests earlier during development.
- Reduce repeated manual verification.
- Improve correlation between different failure signals.
- Extend security testing beyond schema validation.
- Maintain clearer separation between simulated
  and confirmed operational failures.

### Improvement Actions

- Add automated tests alongside new functionality.
- Reuse the existing failure simulation mechanisms.
- Execute regression tests after major changes.
- Classify failures according to available evidence.
- Prioritize secure alert delivery and data minimization.
- Keep documentation focused on implemented behavior
  and verified results.

## 7. Remaining Project Work

The following functionality is planned for Sprint 2:

- Docker lifecycle and container state monitoring.
- Confirmed service crash detection.
- Container restart detection.
- Container OOM detection.
- Simulated host OOM detection.
- GPU OOM and CUDA error detection.
- Operational metrics monitoring.
- Silent stall detection.
- Advanced failure correlation.
- Authenticated HTTPS alert delivery.
- Alert receiver implementation.
- Security and end-to-end testing.
- Final deployment and project documentation.

## 8. Conclusion

Sprint 1 established a functional and tested foundation
for the secure sidecar monitor.

The remaining development phase will focus on advanced
operational failure detection, secure alert transmission,
and verification of the remaining project requirements.