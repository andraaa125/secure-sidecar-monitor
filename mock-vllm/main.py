import time
from uuid import uuid4

from fastapi import FastAPI, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST

from models import (
    ChatMessage,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionChoice,
    TokenUsage,
)

from metrics import (
    registry,
    REQUESTS_RUNNING,
    GENERATION_TOKENS,
    REQUEST_SUCCESS,
)


app = FastAPI(
    title="Mock vLLM Service",
    description="A lightweight simulated vLLM service for monitoring and testing.",
    version="1.0.0"
)


@app.get("/")
def root():
    return {
        "service": "mock-vllm",
        "message": "Mock vLLM service is running."
    }


@app.get("/health", status_code=200)
def health_check():
    return Response(status_code=200)


@app.get("/metrics")
def get_metrics():
    return Response(
        content=generate_latest(registry),
        headers={"Content-Type": CONTENT_TYPE_LATEST}
    )


@app.post(
    "/v1/chat/completions",
    response_model=ChatCompletionResponse
)
def create_chat_completion(
    request: ChatCompletionRequest
):
    REQUESTS_RUNNING.inc()

    try:
        # Generate a synthetic response.
        response_content = "This is a simulated vLLM response."

        # Estimate token usage.
        prompt_tokens = sum(
            len(message.content.split())
            for message in request.messages
        )

        completion_tokens = len(response_content.split())

        response = ChatCompletionResponse(
            id=f"chatcmpl-{uuid4().hex}",
            created=int(time.time()),
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatMessage(
                        role="assistant",
                        content=response_content
                    ),
                    finish_reason="stop"
                )
            ],
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens
            )
        )

        # Record successful generation.
        GENERATION_TOKENS.inc(completion_tokens)
        REQUEST_SUCCESS.inc()

        return response

    finally:
        REQUESTS_RUNNING.dec()