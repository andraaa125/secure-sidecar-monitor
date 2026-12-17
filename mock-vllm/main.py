import os
import time
import asyncio
import logging

from uuid import uuid4

from fastapi import FastAPI, Response, HTTPException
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

from failure_simulator import FailureMode, simulator


logger = logging.getLogger("uvicorn.error")


app = FastAPI(
    title="Mock vLLM Service",
    description="A lightweight simulated vLLM service for monitoring and testing.",
    version="1.3.0"
)


@app.get("/")
def root():
    return {
        "service": "mock-vllm",
        "message": "Mock vLLM service is running."
    }


@app.get("/health")
async def health_check():
    mode = simulator.get_mode()

    if mode == FailureMode.UNAVAILABLE:
        return Response(status_code=503)

    if mode == FailureMode.UNRESPONSIVE:
        await asyncio.sleep(10)

    return Response(status_code=200)


@app.get("/metrics")
def get_metrics():
    return Response(
        content=generate_latest(registry),
        headers={"Content-Type": CONTENT_TYPE_LATEST}
    )


@app.post("/simulate/reset")
def reset_simulation():
    simulator.reset()

    return {
        "status": "healthy",
        "message": "Simulation has been reset."
    }


@app.post("/simulate/crash")
async def simulate_crash():

    # Crash simulation must be explicitly enabled.
    if os.getenv("ENABLE_CRASH_SIMULATION") != "true":
        raise HTTPException(
            status_code=403,
            detail="Crash simulation is disabled."
        )

    # Prevent accidental termination of local test processes.
    if os.name != "posix" or os.getpid() != 1:
        raise HTTPException(
            status_code=403,
            detail="Crash simulation requires the container main process."
        )

    logger.error(
        "SIMULATED SERVICE CRASH: Abnormal process termination."
    )

    # Terminate the application without graceful shutdown.
    # This produces a real container exit with code 1.
    os._exit(1)


@app.post("/simulate/{mode}")
def simulate_failure(mode: FailureMode):
    simulator.set_mode(mode)

    return {
        "simulation": mode.value,
        "message": "Simulation mode activated."
    }


@app.post(
    "/v1/chat/completions",
    response_model=ChatCompletionResponse
)
async def create_chat_completion(
    request: ChatCompletionRequest
):

    REQUESTS_RUNNING.inc()

    try:
        mode = simulator.get_mode()

        # Simulate unavailable service.
        if mode == FailureMode.UNAVAILABLE:
            raise HTTPException(
                status_code=503,
                detail="Service unavailable"
            )

        # Simulate an unresponsive service.
        if mode == FailureMode.UNRESPONSIVE:
            await asyncio.sleep(10)

        # Simulate operational failures.
        if mode in (
            FailureMode.GPU_OOM,
            FailureMode.CUDA_ERROR,
            FailureMode.HOST_OOM
        ):
            raise HTTPException(
                status_code=500,
                detail="Simulated operational failure"
            )

        # Simulate a stalled request for up to 60 seconds.
        if mode == FailureMode.SILENT_STALL:
            for _ in range(60):
                if simulator.get_mode() != FailureMode.SILENT_STALL:
                    break

                await asyncio.sleep(1)
            else:
                raise HTTPException(
                    status_code=504,
                    detail="Simulated request timeout"
                )

            if simulator.get_mode() != FailureMode.HEALTHY:
                raise HTTPException(
                    status_code=503,
                    detail="Service unavailable"
                )

        # Generate a synthetic response.
        response_content = "This is a simulated vLLM response."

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

        GENERATION_TOKENS.inc(completion_tokens)
        REQUEST_SUCCESS.inc()

        return response

    finally:
        REQUESTS_RUNNING.dec()