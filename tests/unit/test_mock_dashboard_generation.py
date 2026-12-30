"""Real local inference adapter, using deterministic HTTP test transport."""
import ast
import asyncio
import json
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from uuid import uuid4
import time

import httpx
from fastapi import HTTPException


class Metric:
    def __init__(self):
        self.value = 0

    def inc(self, amount=1):
        self.value += amount

    def dec(self):
        self.value -= 1


class Mode(Enum):
    HEALTHY = "healthy"
    SILENT_STALL = "silent_stall"
    UNAVAILABLE = "unavailable"
    UNRESPONSIVE = "unresponsive"
    GPU_OOM = "gpu_oom"
    CUDA_ERROR = "cuda_error"
    HOST_OOM = "host_oom"


class ByteStream(httpx.AsyncByteStream):
    def __init__(self, fragments, before):
        self.fragments = fragments
        self.before = before

    async def __aiter__(self):
        for part in self.fragments:
            self.before()
            yield part


class TestMockProgress(IsolatedAsyncioTestCase):
    def setUp(self):
        self.running, self.tokens, self.success = Metric(), Metric(), Metric()
        self.sim = SimpleNamespace(mode=Mode.HEALTHY)
        self.sim.get_mode = lambda: self.sim.mode
        self.observed = []
        self.requests = []

        async def sleep(seconds):
            self.observed.append((self.running.value, self.tokens.value, seconds))
            if self.sim.mode == Mode.SILENT_STALL:
                self.sim.mode = Mode.HEALTHY

        names = {"read_local_model", "demo_fault_check", "demo_completion", "create_chat_completion"}
        constants = {"LOCAL_MODEL_URL", "LOCAL_MODEL_NAME"}
        source = Path(__file__).resolve().parents[2] / "mock-vllm" / "main.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        selected = []
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names:
                n.decorator_list = []
                selected.append(n)
            elif isinstance(n, ast.Assign) and any(isinstance(t,ast.Name) and t.id in constants for t in n.targets):
                selected.append(n)
        self.assertEqual({n.name for n in selected if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}, names)
        self.ns = {"asyncio":SimpleNamespace(sleep=sleep,timeout=asyncio.timeout), "time":time,"uuid4":uuid4,
                   "HTTPException":HTTPException,"simulator":self.sim,"FailureMode":Mode,
                   "REQUESTS_RUNNING":self.running,"GENERATION_TOKENS":self.tokens,"REQUEST_SUCCESS":self.success}
        for name in ("ChatMessage","ChatCompletionRequest","ChatCompletionResponse","ChatCompletionChoice","TokenUsage"):
            self.ns[name] = SimpleNamespace
        exec(compile(ast.Module(body=selected,type_ignores=[]),str(source),"exec"),self.ns)
        self.read = self.ns["read_local_model"]

    def request(self, model="dashboard-demo"):
        return SimpleNamespace(model=model, messages=[SimpleNamespace(content="Explain gravity in one sentence")])

    def bind(self,handler):
        async def read(prompt):
            return await self.read(prompt,transport=httpx.MockTransport(handler))
        self.ns["read_local_model"]=read

    async def test_real_model_output_and_actual_completion_usage(self):
        def handle(request):
            self.requests.append(request)
            self.assertEqual(str(request.url),"http://local-model:8080/v1/chat/completions")
            body=json.loads(request.content)
            self.assertEqual(body["model"],"qwen2.5:0.5b-instruct")
            self.assertEqual(body["messages"][-1]["content"],"Explain gravity in one sentence")
            self.assertTrue(body["stream"])
            self.assertEqual(body["stream_options"], {"include_usage":True})
            records=[{"choices":[{"delta":{"content":"Gravity "},"finish_reason":None}]},
                     {"choices":[{"delta":{"content":"attracts masses."},"finish_reason":None}]},
                     {"choices":[{"delta":{},"finish_reason":"stop"}]},
                     {"choices":[],"usage":{"prompt_tokens":17,"completion_tokens":9}}]
            parts=[b"data: "+json.dumps(r).encode()+b"\n\n" for r in records]
            # Test a split SSE record as a real network can split JSON anywhere.
            first=parts[0]
            parts=[first[:14],first[14:],*parts[1:],b"data: [DONE]\n\n"]
            return httpx.Response(200,stream=ByteStream(parts,lambda:self.observed.append((self.running.value,self.tokens.value))))
        self.bind(handle)
        response=await self.ns["create_chat_completion"](self.request())
        self.assertEqual(response.choices[0].message.content,"Gravity attracts masses.")
        self.assertEqual(response.usage.completion_tokens,9)
        self.assertEqual(self.tokens.value,2) # progress fragments, not falsely reported tokenizer counts
        self.assertEqual(self.observed,[(1,0),(1,0),(1,1),(1,2),(1,2),(1,2)])
        self.assertEqual((self.running.value,self.success.value),(0,1))

    async def test_stalled_request_does_not_contact_model(self):
        self.sim.mode=Mode.SILENT_STALL
        self.bind(lambda _:self.fail("Must not contact inference while stalled"))
        with self.assertRaises(HTTPException) as error:
            await self.ns["create_chat_completion"](self.request())
        self.assertEqual(error.exception.status_code,504)
        self.assertEqual(self.observed,[(1,0,1)])
        self.assertEqual((self.running.value,self.tokens.value,self.success.value),(0,0,0))

    async def test_hardware_errors_and_unavailable_have_real_error_status_no_tokens(self):
        self.bind(lambda _:self.fail("Must not contact inference during fault"))
        for mode,code in ((Mode.GPU_OOM,500),(Mode.HOST_OOM,500),(Mode.CUDA_ERROR,500),(Mode.UNAVAILABLE,503),(Mode.UNRESPONSIVE,504)):
            self.sim.mode=mode
            with self.assertRaises(HTTPException) as error:
                await self.ns["create_chat_completion"](self.request())
            self.assertEqual(error.exception.status_code,code)
            self.assertEqual((self.running.value,self.tokens.value,self.success.value),(0,0,0))

    async def test_existing_mock_model_contract_unchanged(self):
        self.bind(lambda _:self.fail("Regression mock model must remain independent"))
        response=await self.ns["create_chat_completion"](self.request("mock-model"))
        self.assertEqual(response.choices[0].message.content,"This is a simulated vLLM response.")
        self.assertEqual(response.usage.completion_tokens,6)
        self.assertEqual(self.tokens.value,6)
        self.assertEqual(self.observed,[])

    async def test_model_down_returns_error_not_canned_answer(self):
        self.bind(lambda _:httpx.Response(503,content=b"private message"))
        with self.assertRaises(HTTPException) as error:
            await self.ns["create_chat_completion"](self.request())
        self.assertEqual(error.exception.status_code,503)
        self.assertNotIn("private",error.exception.detail)
        self.assertEqual((self.running.value,self.tokens.value,self.success.value),(0,0,0))

    async def test_partial_stream_never_claims_completed_reply(self):
        self.bind(lambda _:httpx.Response(200,content=b'data: {"choices":[{"delta":{"content":"A partial reply"}}]}\n\n'))
        with self.assertRaises(HTTPException) as error:
            await self.ns["create_chat_completion"](self.request())
        self.assertEqual(error.exception.status_code,502)
        self.assertEqual((self.running.value,self.success.value),(0,0))
