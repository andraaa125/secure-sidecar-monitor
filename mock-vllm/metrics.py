from prometheus_client import CollectorRegistry, Gauge, Counter


registry = CollectorRegistry()

REQUESTS_RUNNING = Gauge(
    "vllm:num_requests_running",
    "Number of requests currently being processed",
    registry=registry
)

REQUESTS_WAITING = Gauge(
    "vllm:num_requests_waiting",
    "Number of requests waiting to be processed",
    registry=registry
)

GENERATION_TOKENS = Counter(
    "vllm:generation_tokens_total",
    "Total number of generated tokens",
    registry=registry
)

REQUEST_SUCCESS = Counter(
    "vllm:request_success_total",
    "Total number of successfully completed requests",
    registry=registry
)