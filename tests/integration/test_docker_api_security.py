import json
import subprocess

import pytest


pytestmark = pytest.mark.integration

PROXY_URL = "http://docker-api-proxy:8080"


def run_command(*args):
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=30,
        check=True
    )

    return result.stdout.strip()


def proxy_request(method, path):
    script = f"""
import httpx
import json

response = httpx.request(
    {method!r},
    {PROXY_URL + path!r},
    timeout=10,
    follow_redirects=False
)

print(json.dumps({{
    "status_code": response.status_code,
    "body": response.json(),
    "cache_control": response.headers.get("Cache-Control")
}}))
"""

    output = run_command(
        "docker", "compose", "exec", "-T",
        "monitor", "python", "-c", script
    )

    return json.loads(output)


def inspect_container(container_name):
    output = run_command(
        "docker", "inspect", container_name
    )

    return json.loads(output)[0]


# Authorized operations


@pytest.mark.parametrize(
    "path",
    ["/state", "/events", "/logs"]
)
def test_authorized_read_operations(path):
    response = proxy_request("GET", path)

    assert response["status_code"] == 200
    assert response["cache_control"] == "no-store"


def test_state_contains_only_approved_fields():
    response = proxy_request("GET", "/state")

    expected_fields = {
        "container_id",
        "container_name",
        "status",
        "running",
        "restarting",
        "oom_killed",
        "exit_code",
        "started_at",
        "finished_at",
        "restart_count"
    }

    assert response["status_code"] == 200
    assert set(response["body"]) == expected_fields


def test_state_belongs_to_authorized_container():
    response = proxy_request("GET", "/state")

    container = inspect_container("mock-vllm")

    assert response["status_code"] == 200
    assert response["body"]["container_name"] == "mock-vllm"
    assert response["body"]["container_id"] == container["Id"]


def test_logs_belong_to_authorized_container():
    response = proxy_request("GET", "/logs")

    container = inspect_container("mock-vllm")

    assert response["status_code"] == 200
    assert response["body"]["container_id"] == container["Id"]

    assert set(response["body"]) == {
        "container_id",
        "logs"
    }


# Unauthorized HTTP methods


@pytest.mark.parametrize(
    "method",
    ["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
)
@pytest.mark.parametrize(
    "path",
    ["/state", "/events", "/logs"]
)
def test_unauthorized_http_methods(method, path):
    if method == "HEAD":
        script = f"""
import httpx

response = httpx.head(
    {PROXY_URL + path!r},
    timeout=10
)

print(response.status_code)
"""

        output = run_command(
            "docker", "compose", "exec", "-T",
            "monitor", "python", "-c", script
        )

        assert int(output) == 405

    else:
        response = proxy_request(method, path)

        assert response["status_code"] == 405


# Unauthorized Docker operations


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/containers/json"),
        ("GET", "/images/json"),
        ("GET", "/info"),
        ("GET", "/version"),
        ("GET", "/containers/mock-vllm/json"),
        ("POST", "/containers/create"),
        ("POST", "/containers/mock-vllm/start"),
        ("POST", "/containers/mock-vllm/stop"),
        ("POST", "/containers/mock-vllm/restart"),
        ("POST", "/containers/mock-vllm/kill"),
        ("POST", "/containers/mock-vllm/exec"),
        ("DELETE", "/containers/mock-vllm"),
        ("GET", "/v1.44/containers/json"),
        ("POST", "/v1.44/containers/mock-vllm/stop"),
        ("GET", "/docs"),
        ("GET", "/redoc"),
        ("GET", "/openapi.json")
    ]
)
def test_unauthorized_docker_operations(method, path):
    response = proxy_request(method, path)

    assert response["status_code"] == 403
    assert response["body"] == {
        "detail": "Operation not permitted"
    }


# Unauthorized container access


@pytest.mark.parametrize(
    "path",
    [
        "/containers/sidecar-monitor/json",
        "/containers/sidecar-monitor/logs",
        "/containers/docker-api-proxy/json",
        "/containers/docker-api-proxy/logs",
        "/state/sidecar-monitor",
        "/logs/sidecar-monitor"
    ]
)
def test_unrelated_container_access_is_rejected(path):
    response = proxy_request("GET", path)

    assert response["status_code"] == 403


@pytest.mark.parametrize(
    "path",
    [
        "/state?container=sidecar-monitor",
        "/state?container=docker-api-proxy",
        "/state?container_id=sidecar-monitor",
        "/logs?container=sidecar-monitor",
        "/events?container=sidecar-monitor",
        "/logs?tail=100000",
        "/events?since=0",
        "/state?unexpected=value"
    ]
)
def test_query_parameter_manipulation_is_rejected(path):
    response = proxy_request("GET", path)

    assert response["status_code"] == 400
    assert response["body"] == {
        "detail": "Query parameters not permitted"
    }


# Docker socket and network isolation


def test_monitor_has_no_docker_socket():
    container = inspect_container("sidecar-monitor")

    for mount in container["Mounts"]:
        assert "docker.sock" not in mount["Source"]
        assert "docker.sock" not in mount["Destination"]

    output = run_command(
        "docker", "compose", "exec", "-T",
        "monitor", "python", "-c",
        "import os; print(os.path.exists('/var/run/docker.sock'))"
    )

    assert output == "False"


def test_proxy_has_no_published_ports():
    container = inspect_container("docker-api-proxy")

    port_bindings = container["HostConfig"]["PortBindings"]

    assert not port_bindings


def test_proxy_network_is_internal():
    proxy = inspect_container("docker-api-proxy")

    networks = proxy["NetworkSettings"]["Networks"]

    assert len(networks) == 1

    network_name = next(iter(networks))

    output = run_command(
        "docker", "network", "inspect", network_name
    )

    network = json.loads(output)[0]

    assert network["Internal"] is True


def test_mock_cannot_share_proxy_network():
    mock = inspect_container("mock-vllm")
    proxy = inspect_container("docker-api-proxy")

    mock_networks = set(
        mock["NetworkSettings"]["Networks"]
    )

    proxy_networks = set(
        proxy["NetworkSettings"]["Networks"]
    )

    assert mock_networks.isdisjoint(proxy_networks)


def test_monitor_can_access_both_networks():
    monitor = inspect_container("sidecar-monitor")
    mock = inspect_container("mock-vllm")
    proxy = inspect_container("docker-api-proxy")

    monitor_networks = set(
        monitor["NetworkSettings"]["Networks"]
    )

    mock_networks = set(
        mock["NetworkSettings"]["Networks"]
    )

    proxy_networks = set(
        proxy["NetworkSettings"]["Networks"]
    )

    assert monitor_networks.intersection(mock_networks)
    assert monitor_networks.intersection(proxy_networks)


# Container security configuration


def test_proxy_is_not_privileged():
    container = inspect_container("docker-api-proxy")

    assert container["HostConfig"]["Privileged"] is False


def test_proxy_has_read_only_filesystem():
    container = inspect_container("docker-api-proxy")

    assert container["HostConfig"]["ReadonlyRootfs"] is True


def test_proxy_drops_linux_capabilities():
    container = inspect_container("docker-api-proxy")

    assert "ALL" in container["HostConfig"]["CapDrop"]


def test_proxy_disables_privilege_escalation():
    container = inspect_container("docker-api-proxy")

    security_options = container["HostConfig"]["SecurityOpt"]

    assert "no-new-privileges:true" in security_options


def test_proxy_has_resource_limits():
    container = inspect_container("docker-api-proxy")

    config = container["HostConfig"]

    assert config["Memory"] == 128 * 1024 * 1024
    assert config["MemorySwap"] == config["Memory"]
    assert config["NanoCpus"] == 250_000_000


def test_mock_remains_running_after_security_tests():
    container = inspect_container("mock-vllm")

    assert container["State"]["Running"] is True

def test_events_are_filtered_to_authorized_container():
    mock = inspect_container("mock-vllm")
    monitor = inspect_container("sidecar-monitor")

    # Generate events for an unrelated container.
    run_command("docker", "restart", "sidecar-monitor")

    # Generate events for the authorized container.
    run_command("docker", "restart", "mock-vllm")

    response = proxy_request("GET", "/events")

    assert response["status_code"] == 200

    events = response["body"]

    assert isinstance(events, list)
    assert len(events) > 0

    allowed_actions = {
        "start",
        "stop",
        "die",
        "kill",
        "oom",
        "restart",
        "destroy",
        "create"
    }

    for event in events:
        assert event["container_id"] == mock["Id"]
        assert event["container_id"] != monitor["Id"]
        assert event["action"] in allowed_actions

        assert set(event) == {
            "container_id",
            "action",
            "timestamp",
            "timestamp_nano", "exit_code"
        }

    assert any(
        event["action"] == "start"
        for event in events
    )


def test_logs_have_bounded_response_size():
    response = proxy_request("GET", "/logs")

    assert response["status_code"] == 200

    logs = response["body"]["logs"]

    assert isinstance(logs, str)
    assert len(logs.encode("utf-8")) <= 65536


def test_unauthorized_container_configuration_is_rejected():
    script = """
from config import ProxyConfig

try:
    ProxyConfig.from_env()
except ValueError:
    print("ACCESS_DENIED")
else:
    print("ACCESS_ALLOWED")
"""

    output = run_command(
        "docker", "compose", "exec", "-T",
        "-e", "MONITORED_CONTAINER_NAME=sidecar-monitor",
        "docker-api-proxy", "python", "-c", script
    )

    assert output == "ACCESS_DENIED"


def test_proxy_socket_mount_is_read_only():
    proxy = inspect_container("docker-api-proxy")

    socket_mounts = [
        mount
        for mount in proxy["Mounts"]
        if mount["Destination"] == "/var/run/docker.sock"
    ]

    assert len(socket_mounts) == 1
    assert socket_mounts[0]["RW"] is False
