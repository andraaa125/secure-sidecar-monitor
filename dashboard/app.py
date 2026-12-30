"""Loopback-only UI and API for the monitored development stack."""
import os
import logging
import secrets
from collections import deque
from contextlib import asynccontextmanager
import asyncio
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import ClientDisconnect
from starlette.middleware.trustedhost import TrustedHostMiddleware

from dashboard.actions import ACTIONS, Actions, docker
from dashboard.control import DashboardControl
from dashboard.history import History
from dashboard.telemetry import Telemetry
from dashboard.policy import STALL_FORMAT, parse_stall, recreate_monitor
from dashboard.chat import MAX_PROMPT, send_chat

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).resolve().parent / "static"
ORIGINS = {"http://127.0.0.1:8500", "http://localhost:8500"}


class SwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool


class PolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    stall_seconds: int = Field(ge=30, le=60)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT)


class Runtime:

    def __init__(self):
        self.history = History(ROOT / "runtime" / "incidents.sqlite3")
        self.control = DashboardControl()
        self.local_ai_enabled = os.environ.get("DASHBOARD_LOCAL_AI") == "true"
        self.telemetry = Telemetry(local_ai=self.local_ai_enabled)
        self.actions = Actions(
            self.history, advanced=os.environ.get("DASHBOARD_ADVANCED_TESTS") == "true",
            telemetry=self.telemetry, interactive=True,
        )
        self.csrf = secrets.token_urlsafe(32)
        self.stop_event = Event()
        self.lock = Lock()
        self.email_ready = False
        self.operation_lock = Lock()
        self.chat_gate = Lock()
        self.policy_busy = False
        self.policy_active = None
        self.policy_message = ""
        self.policy_worker = None
        self.worker = Thread(target=self.poll, daemon=True)

    def poll(self):
        recent = deque()
        seen = set()
        while not self.stop_event.is_set():
            try:
                state = docker([
                    "docker", "inspect", "sidecar-monitor", "--format",
                    '{{.State.Running}}|{{range .Config.Env}}'
                    '{{if eq . "ALERT_CHANNEL_CONTROL_FILE=/tmp/dashboard-control.json"}}control;{{end}}'
                    '{{if eq . "ALERT_EMAIL_ENABLED=true"}}email;{{end}}' + STALL_FORMAT + '{{end}}'
                ], timeout=5)
                online = state.startswith("true|")
                ready = online and "control;" in state and "email;" in state
                if ready:
                    try:
                        self.control.refresh()
                    except RuntimeError:
                        ready = False
                else:
                    self.control.clear()
                with self.lock:
                    self.email_ready = ready
                    self.policy_active = parse_stall(state)
                self.history.set_online(online)
                if online:
                    output = docker([
                        "docker", "logs", "--timestamps", "--tail", "600", "sidecar-monitor"
                    ], timeout=8)
                    for line in output.splitlines():
                        if len(line) <= 8192 and line not in seen:
                            self.history.ingest(line)
                            if len(recent) >= 1800:
                                seen.discard(recent.popleft())
                            recent.append(line)
                            seen.add(line)
            except Exception:
                with self.lock:
                    self.email_ready = False
                    self.policy_active = None
                self.history.set_online(False)
            self.stop_event.wait(3)

    def state(self):
        with self.lock:
            ready = self.email_ready and not self.policy_busy
            policy = {"active_seconds": self.policy_active, "busy": self.policy_busy, "message": self.policy_message}
        state = self.history.snapshot()
        control = self.control.read()
        return {
            **state,
            "policy": policy,
            "channels": {
                "email": {"configured": ready, "enabled": ready and control["email"]},
                "sms": {"configured": False, "enabled": False},
            },
            "action": self.actions.snapshot(),
            "chat_busy": self.chat_gate.locked(),
            "local_ai_enabled": self.local_ai_enabled,
            "telemetry": self.telemetry.snapshot(),
        }

    def start_action(self, action):
        with self.operation_lock:
            with self.lock:
                if self.policy_busy:
                    raise RuntimeError("Monitor configuration is changing")
                seconds = self.policy_active
            if action == "silent_stall" and seconds is None:
                raise ValueError("Monitor stall threshold not confirmed")
            if action == "silent_stall" and self.chat_gate.locked():
                raise RuntimeError("Wait for the current chat request")
            if seconds is not None:
                self.actions.stall_threshold_seconds = seconds
            self.actions.start(action)

    def claim_chat(self):
        if not self.operation_lock.acquire(blocking=False):
            raise HTTPException(409, "Dashboard operation in progress")
        try:
            with self.lock:
                if self.policy_busy or self.stop_event.is_set():
                    raise HTTPException(409, "Monitor configuration is changing")
            if not self.chat_gate.acquire(blocking=False):
                raise HTTPException(409, "One chat request at a time")
            try:
                self.actions.register_chat()
            except RuntimeError:
                self.chat_gate.release()
                raise HTTPException(409, "Wait until the silent stall is armed") from None
        finally:
            self.operation_lock.release()

    def start_policy(self, seconds):
        with self.operation_lock:
            if self.actions.snapshot()["active"] or self.chat_gate.locked():
                raise HTTPException(409, "Wait until the test or request finishes")
            with self.lock:
                if self.policy_busy or self.stop_event.is_set():
                    raise HTTPException(409, "Monitor configuration is changing")
                if self.policy_active == seconds:
                    self.policy_message = "Threshold already active."
                    return
                self.policy_busy = True
                self.policy_message = "Applying policy; restarting the monitor only."
            self.policy_worker = Thread(target=self.apply_policy, args=(seconds,), daemon=True)
            self.policy_worker.start()

    def apply_policy(self, seconds):
        try:
            self.control.set_email(False)
            self.history.set_online(False)
            actual = recreate_monitor(seconds, self.actions.advanced)
            self.control.set_email(False)
            with self.lock:
                self.policy_active = actual
                self.policy_message = "Threshold verified on monitor. Email is off; enable it again if needed."
        except Exception:
            with self.lock:
                self.policy_message = "Could not verify the new policy. Check the active value and monitor status."
            self.control.clear()
        finally:
            with self.lock:
                self.policy_busy = False

    def set_email(self, enabled):
        with self.operation_lock:
            return self._set_email(enabled)

    def _set_email(self, enabled):
        with self.lock:
            if self.policy_busy:
                raise HTTPException(409, "Wait until the monitor is configured")
            if enabled and not self.email_ready:
                raise HTTPException(409, "Email delivery not configured")
        try:
            return {"enabled": self.control.set_email(enabled)["email"]}
        except RuntimeError:
            with self.lock:
                self.email_ready = False
            raise HTTPException(503, "Monitor notification switch unavailable") from None

    def shutdown(self):
        if self.policy_worker:
            self.policy_worker.join(timeout=80)
        try:
            self.control.set_email(False)
        except RuntimeError:
            logger.warning("Could not confirm that email is disabled.")
        actions_stopped = self.actions.shutdown()
        self.stop_event.set()
        self.telemetry.shutdown()
        self.worker.join(timeout=15)
        if actions_stopped and not self.worker.is_alive():
            self.history.close()


@asynccontextmanager
async def lifespan(app):
    runtime = Runtime()
    app.state.runtime = runtime
    runtime.worker.start()
    runtime.telemetry.start()
    try:
        yield
    finally:
        runtime.shutdown()


app = FastAPI(
    title="Secure Sidecar Dashboard",
    docs_url=None, redoc_url=None, openapi_url=None,
    lifespan=lifespan,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; img-src 'self'; frame-ancestors 'none'; "
        "object-src 'none'; base-uri 'none'"
    )
    return response


def authorized(request):
    if request.headers.get("origin") not in ORIGINS:
        raise HTTPException(403, "Local dashboard origin required")
    provided = request.headers.get("x-dashboard-token", "").encode("utf-8")
    expected = request.app.state.runtime.csrf.encode("ascii")
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(403, "Invalid dashboard session")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/session")
def session(request: Request):
    return {"token": request.app.state.runtime.csrf}


@app.get("/api/state")
def state(request: Request):
    return request.app.state.runtime.state()


@app.post("/api/channels/{channel}")
async def set_switch(channel: Literal["email", "sms"], request: Request):
    authorized(request)
    body = bytearray()
    try:
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(chunk) > 256 - len(body):
                    raise HTTPException(413, "Request too large")
                body.extend(chunk)
        payload = SwitchRequest.model_validate_json(bytes(body))
    except (ValidationError, ValueError, ClientDisconnect, TimeoutError):
        raise HTTPException(400, "Invalid switch request") from None
    runtime = request.app.state.runtime
    if channel != "email":
        raise HTTPException(409, "SMS provider not configured")
    return await asyncio.to_thread(runtime.set_email, payload.enabled)


@app.post("/api/actions/{action}")
def action(action: str, request: Request):
    authorized(request)
    if action not in ACTIONS:
        raise HTTPException(404, "Unsupported simulation")
    try:
        request.app.state.runtime.start_action(action)
    except ValueError:
        raise HTTPException(409, "Scenario not configured") from None
    except RuntimeError:
        raise HTTPException(409, "Another scenario is running") from None
    return {"status": "started"}


@app.post("/api/policy/stall")
async def set_stall_policy(request: Request):
    authorized(request)
    body = bytearray()
    try:
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(chunk) > 256 - len(body):
                    raise HTTPException(413, "Request too large")
                body.extend(chunk)
        payload = PolicyRequest.model_validate_json(bytes(body))
    except (ValidationError, ValueError, ClientDisconnect, TimeoutError):
        raise HTTPException(400, "Invalid stall threshold") from None
    await asyncio.to_thread(request.app.state.runtime.start_policy, payload.stall_seconds)
    return {"status": "accepted"}

@app.post("/api/chat")
async def chat(request: Request):
    authorized(request)
    body = bytearray()
    try:
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(chunk) > 4096 - len(body):
                    raise HTTPException(413, "Request too large")
                body.extend(chunk)
        payload = ChatRequest.model_validate_json(bytes(body))
        if not payload.prompt.strip():
            raise ValueError("Empty prompt")
    except (ValidationError, ValueError, ClientDisconnect, TimeoutError):
        raise HTTPException(400, "Invalid chat request") from None
    runtime = request.app.state.runtime
    runtime.claim_chat()
    try:
        return await send_chat(payload.prompt.strip())
    finally:
        runtime.chat_gate.release()
