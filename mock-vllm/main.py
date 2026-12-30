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


async def demo_fault_check():
    """Observe configured faults even when they arrive during generation."""
    mode = simulator.get_mode()
    if mode == FailureMode.SILENT_STALL:
        # Keep the actual request active, with no token increments, until reset
        # or the bounded timeout. Retire this request rather than claiming success.
        for _ in range(100):
            if simulator.get_mode() != FailureMode.SILENT_STALL:
                break
            await asyncio.sleep(1)
        raise HTTPException(status_code=504, detail="Stalled request ended")
    if mode == FailureMode.UNRESPONSIVE:
        await asyncio.sleep(10)
        raise HTTPException(status_code=504, detail="Request timed out")
    if mode == FailureMode.UNAVAILABLE:
        raise HTTPException(status_code=503, detail="Service unavailable")
    if mode in (FailureMode.GPU_OOM, FailureMode.CUDA_ERROR, FailureMode.HOST_OOM):
        raise HTTPException(status_code=500, detail="Simulated operational failure")


# Fixed endpoint on the isolated Docker inference network. No external API,
# arbitrary model name, remote tools, downloads, or prompt logging.
LOCAL_MODEL_URL = "http://local-model:8080/v1/chat/completions"
LOCAL_MODEL_NAME = "qwen2.5:0.5b-instruct"


async def read_local_model(prompt, *, transport=None):
    """Stream real output, while preserving the original monitoring contract.

    The legacy vLLM counter is a progress signal here: one increment per
    nonempty streamed output fragment, NOT an exact tokenizer count.
    The final llama.cpp usage object provides the real generated-token count.
    """
    import httpx
    import json

    chunks = []
    total_bytes = 0
    reply_chars = 0
    usage = None
    finished = False
    done = False
    # Lazy import so the bounded RAM allocator does not load inference HTTP code.
    try:
        async with asyncio.timeout(92):
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(connect=3, read=90, write=3, pool=3),
                trust_env=False, follow_redirects=False, transport=transport,
            ) as http:
                async with http.stream("POST", LOCAL_MODEL_URL, json={
                    "model": LOCAL_MODEL_NAME,
                    "messages": [
                        {"role": "system", "content": "Answer the question directly and briefly in the user's language. If unsure, say so."},
                        {"role": "user", "content": prompt},
                    ],
                    "stream": True,
                    "stream_options": {"include_usage": True},
                    "max_tokens": 96,
                    "temperature": 0.3,
                }) as response:
                    if response.status_code != 200:
                        raise HTTPException(status_code=503, detail="Local inference unavailable")
                    pending = bytearray()

                    async for data in response.aiter_bytes():
                        await demo_fault_check()
                        total_bytes += len(data)
                        if total_bytes > 131072:
                            raise HTTPException(status_code=502, detail="Inference response too large")
                        pending.extend(data)
                        while b"\n" in pending:
                            line, _, rest = pending.partition(b"\n")
                            pending = bytearray(rest)
                            line = line.strip()
                            if not line or line.startswith(b":"):
                                continue
                            if not line.startswith(b"data:"):
                                raise HTTPException(status_code=502, detail="Invalid inference stream")
                            payload = line[5:].strip()
                            if payload == b"[DONE]":
                                done = True
                                break
                            try:
                                item = json.loads(payload)
                                if not isinstance(item, dict) or item.get("error"):
                                    raise ValueError()
                                choices = item.get("choices", [])
                                if not isinstance(choices, list) or len(choices) > 1:
                                    raise ValueError()
                                delta = ""
                                if choices:
                                    choice = choices[0]
                                    delta = choice.get("delta", {}).get("content") or ""
                                    if not isinstance(delta, str):
                                        raise ValueError()
                                    reason = choice.get("finish_reason")
                                    if reason is not None:
                                        if reason not in ("stop", "length"):
                                            raise ValueError()
                                        finished = True
                                if item.get("usage") is not None:
                                    usage = item["usage"]
                                    if not isinstance(usage, dict):
                                        raise ValueError()
                            except (ValueError, TypeError, AttributeError):
                                raise HTTPException(status_code=502, detail="Invalid inference response") from None
                            await demo_fault_check()
                            if delta:
                                reply_chars += len(delta)
                                if reply_chars > 4000:
                                    raise HTTPException(status_code=502, detail="Inference reply too large")
                                chunks.append(delta)
                                GENERATION_TOKENS.inc()
                        if done:
                            break
                        if len(pending) > 16384:
                            raise HTTPException(status_code=502, detail="Invalid inference stream")
        if not done or not finished or usage is None or not chunks:
            raise HTTPException(status_code=502, detail="Inference stream incomplete")
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if (type(prompt_tokens) is not int or not 0 <= prompt_tokens <= 4096
                or type(completion_tokens) is not int or not 1 <= completion_tokens <= 512):
            raise HTTPException(status_code=502, detail="Invalid inference usage")
        return "".join(chunks).strip(), prompt_tokens, completion_tokens
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(status_code=504, detail="Local inference timed out") from None
    except (httpx.HTTPError, OSError):
        raise HTTPException(status_code=503, detail="Local inference unavailable") from None


async def demo_completion(request):
    # A fault armed before submission is handled before reaching the real model.
    await demo_fault_check()
    prompt = request.messages[-1].content if request.messages else ""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 500:
        raise HTTPException(status_code=400, detail="Invalid local chat request")
    response_content, prompt_tokens, completion_tokens = await read_local_model(prompt)
    await demo_fault_check()
    if not response_content:
        raise HTTPException(status_code=502, detail="Empty inference reply")
    response = ChatCompletionResponse(
        id=f"chatcmpl-{uuid4().hex}",
        created=int(time.time()),
        model=request.model,
        choices=[ChatCompletionChoice(index=0,
            message=ChatMessage(role="assistant", content=response_content),
            finish_reason="stop")],
        usage=TokenUsage(prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens),
    )
    REQUEST_SUCCESS.inc()
    return response


@app.post(
    "/v1/chat/completions",
    response_model=ChatCompletionResponse
)
async def create_chat_completion(
    request: ChatCompletionRequest
):

    REQUESTS_RUNNING.inc()

    try:
        if request.model == "dashboard-demo":
            return await demo_completion(request)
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

        # Simulate a stalled request for up to 100 seconds.
        if mode == FailureMode.SILENT_STALL:
            for _ in range(100):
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