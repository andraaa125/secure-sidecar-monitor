
# Technology Stack

## 1. Selected Technologies

| Technology | Purpose |
|---|---|
| Python 3.12 | Main programming language |
| FastAPI | Mock vLLM API and alert receiver |
| Uvicorn | ASGI server for FastAPI applications |
| Docker SDK for Python | Docker API communication |
| HTTPX | HTTP monitoring and HTTPS alert delivery |
| Pydantic | Data and alert schema validation |
| Prometheus Client | Application metrics |
| Python Logging | Local operational logging |
| Pytest | Automated testing |
| Docker | Containerization |
| Docker Compose | Container orchestration |
| Git and GitHub | Version control |
| Trello | Project management |
| Visual Studio Code | Development environment |

## 2. Programming Language Selection

| Language | Advantages | Limitations |
|---|---|---|
| Python | Simple development, Docker SDK and strong AI ecosystem | Dynamic typing and lower performance for CPU-intensive tasks |
| C# / .NET | Strong typing, performance and structured development | Less direct alignment with the Python-based vLLM ecosystem |

Python was selected because it supports the required
monitoring, API communication and testing mechanisms
while keeping the PoC relatively simple.

## 3. Component Technology Stack

### Mock vLLM Service

- Python
- FastAPI
- Uvicorn
- Prometheus Client
- Python Logging

### Sidecar Monitor

- Python
- Docker SDK for Python
- HTTPX
- Pydantic
- Python Logging

### Alert Receiver

- Python
- FastAPI
- Uvicorn
- Pydantic
- HTTPS with TLS
- Bearer token authentication

### Infrastructure

- Docker
- Docker Compose
- Linux-based containers
- Restricted Docker API access

### Testing

- Pytest
- HTTPX
- Docker-based integration testing
- Controlled failure scenarios

## 4. Technology Selection Rationale

| Technology | Reason for Selection |
|---|---|
| Python | Simple implementation and compatibility with the AI ecosystem. |
| FastAPI | Lightweight API development and automatic validation. |
| Uvicorn | Supports running FastAPI applications. |
| Docker SDK | Provides programmatic access to Docker resources. |
| HTTPX | Supports HTTP requests, timeouts and TLS certificate validation. |
| Pydantic | Supports structured data models and schema validation. |
| Prometheus Client | Supports exposing operational metrics. |
| Pytest | Supports unit and integration testing. |
| Docker | Provides isolated and reproducible environments. |
| Docker Compose | Simplifies multi-container deployment. |

## 5. Security Technologies and Mechanisms

- HTTPS with TLS certificate validation.
- Bearer token authentication.
- Fixed JSON alert schema.
- Strict field and value validation.
- Secret management outside source code.
- Restricted Docker API access.
- Docker network isolation.
- Local processing of operational signals.

The final Docker API access mechanism and TLS configuration
will be selected during system architecture design.

## 6. Dependency Management

- Use Python requirements.txt files for each component.
- Pin dependency versions during implementation.
- Use Python 3.12 container images.
- Keep dependencies limited to required libraries.
- Review dependencies for known security vulnerabilities.

## 7. Development Environment

- Windows host operating system.
- Docker Desktop with Linux containers.
- Visual Studio Code.
- Git and GitHub.
- PowerShell terminal.

Dedicated NVIDIA hardware is not required for the simulated
failure scenarios.

## 8. References

- Python:
  https://docs.python.org/3.12/

- FastAPI:
  https://fastapi.tiangolo.com/

- Uvicorn:
  https://www.uvicorn.org/

- Docker SDK for Python:
  https://docker-py.readthedocs.io/

- HTTPX:
  https://www.python-httpx.org/

- Pydantic:
  https://docs.pydantic.dev/

- Prometheus Client:
  https://prometheus.github.io/client_python/

- Pytest:
  https://docs.pytest.org/

- Docker:
  https://docs.docker.com/
