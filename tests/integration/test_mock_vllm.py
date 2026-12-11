import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


MOCK_PATH = (
    Path(__file__).resolve().parents[2]
    / "mock-vllm"
    / "main.py"
)

spec = importlib.util.spec_from_file_location(
    "mock_vllm_app",
    MOCK_PATH
)

mock_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mock_module)


@pytest.fixture
def client():

    with TestClient(mock_module.app) as test_client:

        test_client.post("/simulate/reset")

        yield test_client

        test_client.post("/simulate/reset")


@pytest.fixture
def chat_payload():

    return {
        "model": "mock-model",
        "messages": [
            {
                "role": "user",
                "content": "Hello"
            }
        ]
    }


def test_root_endpoint(client):

    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["service"] == "mock-vllm"


def test_healthy_endpoint(client):

    response = client.get("/health")

    assert response.status_code == 200
    assert response.content == b""


def test_metrics_endpoint(client):

    response = client.get("/metrics")

    assert response.status_code == 200

    expected_metrics = [
        "vllm:num_requests_running",
        "vllm:num_requests_waiting",
        "vllm:generation_tokens_total",
        "vllm:request_success_total"
    ]

    for metric in expected_metrics:
        assert metric in response.text


def test_chat_completion(client, chat_payload):

    response = client.post(
        "/v1/chat/completions",
        json=chat_payload
    )

    assert response.status_code == 200

    data = response.json()

    assert data["object"] == "chat.completion"
    assert data["model"] == "mock-model"

    assert (
        data["choices"][0]["message"]["content"]
        == "This is a simulated vLLM response."
    )

    usage = data["usage"]

    assert usage["total_tokens"] == (
        usage["prompt_tokens"]
        + usage["completion_tokens"]
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"messages": []},
        {"model": "mock-model", "messages": []},
        {
            "model": "mock-model",
            "messages": [
                {"role": "invalid", "content": "Hello"}
            ]
        },
        {
            "model": "mock-model",
            "messages": [
                {"role": "user", "content": "Hello"}
            ],
            "temperature": 5
        },
        {
            "model": "mock-model",
            "messages": [
                {"role": "user", "content": "Hello"}
            ],
            "stream": True
        }
    ]
)
def test_invalid_chat_request(client, payload):

    response = client.post(
        "/v1/chat/completions",
        json=payload
    )

    assert response.status_code == 422


def test_service_unavailability(client, chat_payload):

    response = client.post("/simulate/unavailable")

    assert response.status_code == 200
    assert client.get("/health").status_code == 503

    response = client.post(
        "/v1/chat/completions",
        json=chat_payload
    )

    assert response.status_code == 503


@pytest.mark.parametrize(
    "mode",
    ["gpu_oom", "cuda_error", "host_oom"]
)
def test_operational_failure_simulation(
    client,
    chat_payload,
    mode
):

    response = client.post(f"/simulate/{mode}")

    assert response.status_code == 200

    response = client.post(
        "/v1/chat/completions",
        json=chat_payload
    )

    assert response.status_code == 500


def test_simulation_reset(client):

    client.post("/simulate/unavailable")

    assert client.get("/health").status_code == 503

    response = client.post("/simulate/reset")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert client.get("/health").status_code == 200


def test_invalid_simulation_mode(client):

    response = client.post("/simulate/unknown-mode")

    assert response.status_code == 422


def test_metrics_exclude_prompt_content(client, chat_payload):

    confidential_marker = "SYNTHETIC_CONFIDENTIAL_DATA"

    chat_payload["messages"][0]["content"] = (
        confidential_marker
    )

    response = client.post(
        "/v1/chat/completions",
        json=chat_payload
    )

    assert response.status_code == 200

    metrics = client.get("/metrics")

    assert confidential_marker not in metrics.text