# End-to-End Failure Demonstration

Date: 27 December 2026

## Demonstration results

| Scenario | Result | Evidence |
|---|---|---|
| Application startup | Passed | All three containers and local dashboard started |
| Healthy operation | Passed | HTTP 200 during observed healthy operation |
| Service crash | Passed | SERVICE_CRASH alert from Docker inspection |
| Container restart | Passed | CONTAINER_RESTART alert |
| Container OOM | Passed | CONTAINER_OOM alert at 21:36:16, controlled 64 MiB limit |
| Host OOM | Passed | Simulated HOST_OOM alert at 21:34:41 |
| GPU OOM | Passed | GPU_OOM alert from application logs |
| CUDA error | Passed | CUDA_ERROR alert from application logs |
| Silent stall | Passed | SILENT_STALL alert at 20:32:39 |
| SMTP delivery | Passed | Actual Gmail notification received at 21:48 |
| Confidentiality | Passed for tested scenario | Synthetic prompt marker absent from email |
| Recovery | Passed | Service recovered following controlled container OOM |
| Repeated failures | Passed | Multiple GPU OOM incidents detected |
| HTTPS webhook | Not applicable | SMTP selected as external delivery channel |

All displayed times are local time.

## Limitations

- GPU and host OOM events are simulated.
- Container OOM testing uses a restricted container memory allocation.
- Repeated crash requests while the target is stopped can produce test action errors.
- Confidentiality verification covers the tested synthetic prompt and structured alert.
- Real vLLM infrastructure and GPU hardware validation remain future improvements.
- SMS and HTTPS webhook delivery are outside the final implementation scope.
