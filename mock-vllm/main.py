import time
from uuid import uuid4

from fastapi import FastAPI

from models import (
    ChatMessage,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionChoice,
    TokenUsage,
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


@app.post(
    "/v1/chat/completions",
    response_model=ChatCompletionResponse
)
def create_chat_completion(
    request: ChatCompletionRequest
):
    # Generate a synthetic response without using a real LLM.
    response_content = "This is a simulated vLLM response."

    # Estimate token usage for simulation purposes.
    prompt_tokens = sum(
        len(message.content.split())
        for message in request.messages
    )

    completion_tokens = len(response_content.split())

    return ChatCompletionResponse(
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