
# Secure Sidecar Monitor for vLLM Services

## Project Overview

This project is a Computer Science final project developed
in collaboration with Ownlytic ApS.

The project aims to design, implement and evaluate a secure,
containerized sidecar monitor for locally hosted vLLM services.

The monitor is intended to detect operational failures and
notify responsible personnel without exposing confidential data.

## Project Objectives

- Detect service crashes.
- Detect host and container out-of-memory events where observable.
- Detect GPU out-of-memory errors.
- Detect CUDA and GPU errors.
- Detect container restarts.
- Detect silent stalls.
- Generate structured and sanitized alerts.
- Deliver alerts through an authenticated HTTPS webhook.
- Prevent confidential information from leaving the local environment.

## Proposed Technology Stack

- Python
- FastAPI
- Docker
- Docker Compose
- HTTPS and TLS
- pytest
- Git

## Project Structure

- `monitor/` - Sidecar monitoring application.
- `mock-vllm/` - Simulated vLLM testing environment.
- `alert-receiver/` - Webhook receiver for testing alert delivery.
- `tests/` - Automated tests.
- `docs/` - Technical documentation and design decisions.

## Security Principles

- Data minimization.
- Least privilege.
- Separation of concerns.
- Secure secret management.
- Authenticated and encrypted communication.
- Outbound-only alert delivery.

## Scope and Limitations

This project is an academic proof of concept.

A simulated vLLM environment will be used for controlled and
reproducible failure testing.

GPU and CUDA failure signals will be simulated due to the
absence of compatible NVIDIA hardware.

## Project Status

Under development.

## Confidentiality

This project is developed for educational purposes in
collaboration with Ownlytic ApS.

Company-related materials must not be distributed without
appropriate written permission.
