"""One bounded local inference request. No prompt or reply persistence."""
import asyncio
import json
import time

import httpx

CHAT_URL = "http://127.0.0.1:8000/v1/chat/completions"
MAX_PROMPT = 500
MAX_REPLY_BYTES = 16384
CHAT_TIMEOUT = 112


def result(state, started, **fields):
    return {"state": state, "elapsed_ms": round((time.monotonic() - started) * 1000), **fields}


async def send_chat(prompt, *, transport=None):
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT:
        raise ValueError("Invalid chat prompt")
    started = time.monotonic()
    try:
        # Fixed localhost destination; do not honor environment proxies or redirects.
        async with asyncio.timeout(CHAT_TIMEOUT):
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(connect=3, read=106, write=3, pool=3),
                trust_env=False, follow_redirects=False, transport=transport,
            ) as http:
                async with http.stream("POST", CHAT_URL, json={
                    "model": "dashboard-demo",
                    "messages": [{"role": "user", "content": prompt}],
                }) as response:
                    if response.status_code != 200:
                        # Only HTTP status; don't pass raw upstream error content.
                        return result("http_error", started, http_status=response.status_code)
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(chunk) > MAX_REPLY_BYTES - len(body):
                            return result("invalid_reply", started)
                        body.extend(chunk)
                    try:
                        data = json.loads(body)
                        answer = data["choices"][0]["message"]["content"]
                        count = data["usage"]["completion_tokens"]
                        if (not isinstance(answer, str) or not 1 <= len(answer) <= 4000
                                or type(count) is not int or not 0 <= count <= 4000):
                            raise ValueError("Invalid reply")
                    except (ValueError, KeyError, IndexError, TypeError):
                        return result("invalid_reply", started)
                    return result("success", started, http_status=200, answer=answer,
                                  completion_tokens=count)
    except (TimeoutError, httpx.TimeoutException):
        return result("timeout", started)
    except (httpx.HTTPError, OSError):
        return result("unreachable", started)
