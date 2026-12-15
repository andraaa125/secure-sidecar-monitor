import pytest

from config import MonitorConfig


@pytest.fixture(autouse=True)
def clear_monitor_environment(monkeypatch):

    variables = [
        "MONITORED_SERVICE_ID",
        "VLLM_BASE_URL",
        "MONITOR_INTERVAL_SECONDS",
        "HTTP_TIMEOUT_SECONDS"
    ]

    for variable in variables:
        monkeypatch.delenv(variable, raising=False)


def test_default_configuration():

    config = MonitorConfig.from_env()

    assert config.service_id == "mock-vllm"
    assert config.base_url == "http://mock-vllm:8000"
    assert config.interval_seconds == 5
    assert config.timeout_seconds == 3


def test_custom_configuration(monkeypatch):

    monkeypatch.setenv(
        "VLLM_BASE_URL",
        "http://localhost:9000/"
    )

    monkeypatch.setenv(
        "MONITOR_INTERVAL_SECONDS", "2"
    )

    monkeypatch.setenv(
        "HTTP_TIMEOUT_SECONDS", "1"
    )

    config = MonitorConfig.from_env()

    assert config.base_url == "http://localhost:9000"
    assert config.interval_seconds == 2
    assert config.timeout_seconds == 1


@pytest.mark.parametrize(
    "variable, value",
    [
        ("MONITOR_INTERVAL_SECONDS", "0"),
        ("MONITOR_INTERVAL_SECONDS", "-1"),
        ("MONITOR_INTERVAL_SECONDS", "invalid"),
        ("HTTP_TIMEOUT_SECONDS", "0"),
        ("HTTP_TIMEOUT_SECONDS", "-3"),
        ("HTTP_TIMEOUT_SECONDS", "nan"),
        ("HTTP_TIMEOUT_SECONDS", "inf"),
        ("MONITORED_SERVICE_ID", "unauthorized-service"),
        ("VLLM_BASE_URL", "ftp://localhost"),
        ("VLLM_BASE_URL", "http://"),
        ("VLLM_BASE_URL", "http://user:password@localhost"),
        ("VLLM_BASE_URL", "http://localhost?secret=value"),
        ("VLLM_BASE_URL", "http://localhost#fragment"),
    ]
)
def test_invalid_configuration(
    monkeypatch,
    variable,
    value
):

    monkeypatch.setenv(variable, value)

    with pytest.raises(ValueError):
        MonitorConfig.from_env()

def test_default_docker_proxy_configuration(monkeypatch):

    monkeypatch.delenv(
        "DOCKER_PROXY_URL", raising=False
    )

    monkeypatch.delenv(
        "DOCKER_TIMEOUT_SECONDS", raising=False
    )

    config = MonitorConfig.from_env()

    assert config.docker_proxy_url == (
        "http://docker-api-proxy:8080"
    )

    assert config.docker_timeout_seconds == 6.0


def test_custom_docker_timeout(monkeypatch):

    monkeypatch.setenv(
        "DOCKER_TIMEOUT_SECONDS", "8"
    )

    config = MonitorConfig.from_env()

    assert config.docker_timeout_seconds == 8.0


@pytest.mark.parametrize(
    "value",
    ["0", "-1", "nan", "inf", "invalid"]
)
def test_invalid_docker_timeout(monkeypatch, value):

    monkeypatch.setenv(
        "DOCKER_TIMEOUT_SECONDS", value
    )

    with pytest.raises(ValueError):
        MonitorConfig.from_env()


@pytest.mark.parametrize(
    "url",
    [
        "http://mock-vllm:8000",
        "http://localhost:8080",
        "https://example.com",
        "http://docker-api-proxy:8080/state",
        "http://docker-api-proxy:8080?container=other"
    ]
)
def test_unauthorized_docker_proxy_url(monkeypatch, url):

    monkeypatch.setenv("DOCKER_PROXY_URL", url)

    with pytest.raises(ValueError):
        MonitorConfig.from_env()