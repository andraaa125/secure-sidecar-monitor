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