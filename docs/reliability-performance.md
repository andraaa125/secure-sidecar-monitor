# Reliability and Performance Evaluation

**Evaluation date:** 27 December 2026  
**Scope:** Secure Sidecar Monitor proof of concept, Docker Desktop on a Windows PC, simulated vLLM service. Measurements include earlier retained dashboard records (18 December) and the hardened deployment (27 December).

## 1. Evaluation method and requirements

The evaluation uses existing automated unit and Docker API integration tests, controlled mock failure scenarios, Docker logs, retained local dashboard timestamps and a single `docker stats --no-stream` measurement. No stress-testing software or additional monitoring infrastructure is required.

The initial performance targets in `docs/requirements.md` are:

| Requirement | Target |
|---|---|
| Monitoring interval | 5 seconds |
| Observable non-stall failure detection | Maximum 15 seconds |
| Silent stall detection | 30 seconds without expected generation progress |
| Monitor memory usage | Maximum 128 MB in normal operation |

Detection latency is measured from the recorded dashboard simulation request to the structured alert timestamp. For an immediate synthetic failure this approximates trigger-to-classification latency; it also includes local request scheduling, simulation overhead, polling and any correlation/termination classification delay. It is not necessarily the exact time from the underlying Docker event. The SMTP delivery latency is measured separately, from alert creation to the recorded server acceptance (`DELIVERED`) result, including queue and transport time. These are individual observations, not percentile or worst-case guarantees.

## 2. Failure detection latency

| Scenario | Date | Trigger-to-alert | Evaluation against target |
|---|---|---:|---|
| Container restart | 18 Dec | 6.59 s | Within 15 s |
| GPU OOM (simulated) | 18 Dec | 3.40 s | Within 15 s |
| CUDA error (simulated) | 18 Dec | 0.71 s | Within 15 s |
| GPU OOM (simulated, hardened deployment) | 27 Dec | 3.78 s | Within 15 s |
| Service crash (controlled process exit) | 27 Dec | Approx. 18 s | Above 15 s; improvement identified |
| Silent generation stall | 27 Dec | Approx. 32 s | Consistent with configured 30 s threshold and 5 s polling interval |

The first four observations are calculated from UTC timestamps stored in SQLite. The crash and silent stall values are approximate, derived from the dashboard's second-resolution timestamps. The first crash simulation completed at 20:30:21 local time and the monitor emitted `SERVICE_CRASH` at 20:30:39; another crash request made while the target was already stopped produced a test error. The second click is not used as the detection start. The earlier repeated crash attempts are not treated as independent measurements.

The silent stall was requested at 20:32:07, detected at 20:32:39, completed at 20:32:49 and the observation was cleared at 20:32:54. This demonstrates detection and recovery; the threshold represents the required period of absent progress, not a deadline of exactly 30 seconds from the button click.

The non-stall target was met in the four precise observations but not in the approximate crash observation. Docker polling and the termination/correlation evidence policy may contribute to this delay. The target must not be reported as universally satisfied. Additional controlled timing repetitions and tuning the termination classification window are potential improvements. Container OOM and host OOM are functionally tested elsewhere; separate validated latency values for them are not claimed here.

## 3. SMTP delivery latency

| Alert | Date | Creation to SMTP acceptance |
|---|---|---:|
| CUDA_ERROR | 18 Dec | 2.681 s |
| GPU_OOM | 27 Dec | 2.933 s |

Mean of two delivery observations: **2.807 s**. The second alert was received in the Gmail inbox after container hardening. The measured endpoint is SMTP acceptance, not guaranteed final mailbox receipt or an end-to-end service-level guarantee. Detection and transport are independent stages of the pipeline, and delivery is asynchronous.

## 4. Resource efficiency

The following was measured with the base stack running in a healthy, normal state on 27 December, before the next dashboard measurement session. Values are one snapshot rather than averages or peaks under sustained load.

| Container | CPU snapshot | Memory usage | Configured memory limit | Memory utilization |
|---|---:|---:|---:|---:|
| Mock vLLM | 0.76% | 35.57 MiB | 256 MiB | 13.89% |
| Sidecar monitor | 0.00% | 36.07 MiB | 128 MiB | 28.18% |
| Docker API proxy | 2.38% | 41.96 MiB | 128 MiB | 32.78% |

The monitor's observed memory use is below the specified 128 MB normal-operation target. The configured Docker cap is 128 MiB. The monitor plus proxy used approximately 78.03 MiB in this snapshot. A CPU display of 0.00% represents that sampling interval, not continuous zero CPU consumption. The host-side dashboard and Docker Desktop overhead are not included in the container resource measurements. No sustained load, peak-memory or long-running soak benchmark was performed.

## 5. Reliability and fault tolerance

| Acceptance criterion | Evidence and evaluation |
|---|---|
| Monitoring continues during temporary target service failures | Controlled process crash detected while the monitor remained operational; `Restore healthy state` brought the mock back, and the dashboard recorded `Service recovered`. Silent stall detected and cleared. |
| Monitoring continues during temporary alert delivery failures | Delivery is handled by independent asynchronous workers rather than synchronous SMTP in the monitoring loops. Unit tests simulate transient and permanent delivery errors, retries and independent channels. A real external SMTP outage was not deliberately induced in this evaluation. |
| Docker API interruptions are handled | During the 27 Dec hardened deployment startup, Docker state/events APIs were initially `UNREACHABLE` at 18:47:07 UTC, while health and metrics were available. State and events recovered to `AVAILABLE` at 18:47:15 UTC without restarting the monitor. |
| Retry behavior is bounded | Default maximum three delivery attempts, one-second retry delay and eight-second SMTP timeout setting in email deployment. Unit tests cover transient retry, retry limit and permanent failure not retried. Actual elapsed retry time depends on channel behavior and scheduling. |
| Alert queue memory usage is bounded | Default capacity 100 pending entries per configured channel; non-blocking submission and explicit queue-overflow outcome. Queue capacity and overflow are tested. This bounds queue entries, not a measured worst-case byte overhead. |
| Graceful shutdown is implemented and verified | On 27 Dec, a manual monitor restart recorded lifecycle and metrics workers stopping and `Sidecar monitor stopped` at 19:36:06.298 UTC. Pending alert shutdown behavior is covered by a delivery unit test. |
| Monitor restart behavior evaluated | The same restart logged `Sidecar monitor started` at 19:36:11.907 UTC, and healthy HTTP/metrics/Docker API status at 19:36:12.285–12.319 UTC. Approx. 5.99 s elapsed between the stopped log and the first healthy status. The dashboard is separate and its bounded SQLite incident history persists on the host. Delivery queues and detector state are in memory; the demo notification control resides in tmpfs and is cleared by container restart. |
| Monitoring latency measured | Section 2; partial attainment of the stated targets, with the crash delay explicitly identified. |
| Delivery latency measured separately | Section 3; two observed SMTP acceptance times. |
| CPU and memory consumption measured | Section 4; healthy-state single snapshot. |
| Results compared with requirements | Sections 1–4, including unmet crash target and limited sampling. |
| Reliability limitations documented | Section 6. |

### Automated verification evidence

After security hardening, the following command completed with **449 passed in 191.96 seconds** on 27 December:

```powershell
python -m pytest -q tests/unit tests/integration/test_docker_api_security.py
```

Relevant tests in `tests/unit/test_alert_delivery.py` include `test_transient_failure_retried`, `test_retry_limit_enforced`, `test_permanent_failure_not_retried`, `test_bounded_queue_overflow`, `test_channels_operate_independently` and `test_pending_alert_reported_on_shutdown`. The suite also covers detector state, Docker monitor behavior, failure correlation and the dashboard control path. Final full-system regression is a separate verification activity.

## 6. Reliability limitations and future improvements

- Tune and repeat crash timing tests to investigate and address the observed miss of the 15-second target while preserving correct distinction between crash, normal shutdown and OOM.
- The 5-second polling interval, request timeouts, worker scheduling and correlation policy affect detection latency. Periodic sampling can miss brief events.
- A single PC, Docker daemon or monitor outage can stop observation. No external watchdog, failover or guaranteed autonomous monitor restart is configured in the evaluated POC.
- Pending notifications can be lost when the monitor stops or crashes; the queue is bounded and not durable. SMTP retry can produce duplicates and SMTP acceptance is not a guaranteed inbox delivery receipt. Persistent delivery and idempotent downstream processing are future improvements.
- Full host and GPU OOM cannot be safely reproduced on the development laptop; those scenarios use synthetic signals. A production vLLM/GPU environment is required for hardware validation.
- Measure latency across multiple repetitions, CPU/RAM over sustained representative loads, queue saturation under load and independently injected SMTP/Docker API outages before making production performance or availability claims.
- A repeated crash command while the mock is already stopped produces a test error; disabling inapplicable simulation buttons would improve usability, rather than changing failure classification.

**Conclusion:** The POC demonstrates monitoring independence, controlled recovery, bounded delivery behavior and low observed normal-operation resource use. It meets several measured performance targets but does not establish a universal 15-second detection guarantee. The remaining limitations are explicitly retained for future improvements.
