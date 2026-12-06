
# Mock vLLM Service

## 1. Purpose

The Mock vLLM Service simulates a vLLM-based LLM service without requiring a real language model, NVIDIA GPU or confidential client data.

It provides a controlled environment for developing and testing the sidecar monitor.

## 2. Implementation

The service is implemented using Python 3.12, FastAPI, Pydantic and Uvicorn.

### File Structure

| File | Description |
|---|---|
| main.py | FastAPI application and API endpoints |
| models.py | Request and response validation models |
| requirements.txt | Python dependencies |
| Dockerfile | Container image configuration |
| .dockerignore | Files excluded from the Docker build context |

## 3. API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | / | Returns the service status message |
| POST | /v1/chat/completions | Returns a synthetic chat completion |
| GET | /docs | Provides interactive API documentation |

The chat completions endpoint reproduces a subset of the vLLM API structure.

It generates a response containing a unique identifier, timestamp, model name, assistant message and estimated token usage.

No real model inference is performed.

## 4. Request Validation

Pydantic validates incoming requests.

The following rules are implemented:

- A model name field is required.
- At least one message is required.
- Supported roles are system, user and assistant.
- Temperature must be between 0 and 2.
- Maximum tokens must be greater than zero.
- Streaming is not supported.

Invalid requests return HTTP 422.

## 5. Docker Configuration

The service is packaged using the python:3.12-slim base image.

| Property | Configuration |
|---|---|
| Image name | mock-vllm:1.0.0 |
| Container name | mock-vllm |
| Container port | 8000 |
| Host address | 127.0.0.1 |
| Memory limit | 256 MiB |
| CPU limit | 0.5 CPU |
| Additional swap | Disabled |
| Runtime user | appuser |
| GPU | Not required |

### Build and Run

Execute the following commands from the mock-vllm directory.

Build the image:

```powershell
docker build -t mock-vllm:1.0.0 .
```

Run the container:

```powershell
docker run -d --name mock-vllm --memory=256m --memory-swap=256m --cpus=0.5 -p 127.0.0.1:8000:8000 mock-vllm:1.0.0
```

Verify the container:

```powershell
docker ps
docker logs mock-vllm
docker stats mock-vllm --no-stream
```

Stop the container:

```powershell
docker stop mock-vllm
```

## 6. Security Considerations

The service implements the following initial security measures:

- Non-root container execution.
- CPU and memory resource limits.
- Localhost-only port publishing.
- Exclusion of unnecessary files from the Docker build context.
- Input validation using Pydantic.
- Synthetic data instead of confidential client data.

FastAPI validation responses may contain request input. The sidecar monitor must not include this information in external alerts.

## 7. Manual Testing

Test date: 6 December 2026.

Testing was performed using Swagger UI, PowerShell and Docker CLI.

### Functional Test Results

| ID | Test Case | Expected Result | Actual Result | Status |
|---|---|---|---|---|
| TC-01 | Valid chat request | HTTP 200 | HTTP 200 | PASS |
| TC-02 | Missing model | HTTP 422 | HTTP 422 | PASS |
| TC-03 | Empty messages | HTTP 422 | HTTP 422 | PASS |
| TC-04 | Invalid message role | HTTP 422 | HTTP 422 | PASS |
| TC-05 | Invalid temperature | HTTP 422 | HTTP 422 | PASS |
| TC-06 | Unsupported streaming | HTTP 422 | HTTP 422 | PASS |
| TC-07 | Containerized root endpoint | HTTP 200 | HTTP 200 | PASS |
| TC-08 | Containerized chat endpoint | HTTP 200 | HTTP 200 | PASS |
| TC-09 | Synthetic response | Expected response | Correct response | PASS |
| TC-10 | Token usage | Total of 9 | Total of 9 | PASS |
| TC-11 | Docker application logs | Requests recorded | Requests recorded | PASS |
| TC-12 | Containerized invalid request | HTTP 422 | HTTP 422 | PASS |
| TC-13 | Availability after invalid request | Service remains available | Service available | PASS |

All 13 manual functional tests passed.

### Container Verification

| Verification | Result | Status |
|---|---|---|
| Docker image build | Successful | PASS |
| Container startup | Successful | PASS |
| Memory limit | 256 MiB | PASS |
| CPU limit | 0.5 CPU | PASS |
| Additional swap configuration | Disabled | PASS |
| Runtime user | appuser | PASS |
| User ID | 999 | PASS |
| Localhost port binding | 127.0.0.1:8000 | PASS |

### Resource Measurements

| Metric | Measured Value |
|---|---|
| Memory usage | 33.61 MiB |
| Memory utilization | 13.13% |
| CPU usage | 0.17% |
| Image disk usage | 200 MB |
| Image content size | 48.5 MB |
| Initial build duration | 14.9 seconds |

Resource usage was measured while the service was idle. These measurements do not represent performance under load.

## 8. Limitations

- No real LLM inference or GPU processing.
- Partial vLLM API compatibility.
- Token usage is estimated using word counts.
- Temperature and maximum tokens are validated but do not control the synthetic response.
- Streaming is not supported.
- Automated testing and vulnerability scanning have not yet been performed.
- The base image is not pinned by digest.

## 9. Next Steps

- Implement the health endpoint.
- Implement Prometheus-compatible metrics.
- Implement controlled failure simulation.
- Integrate the service with the sidecar monitor.
