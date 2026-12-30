"""Local chat transport, interactive stall, and independent metric sampling."""
import asyncio
import json
import time
from datetime import datetime, timezone
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

import httpx
from dashboard.chat import send_chat, CHAT_URL
from dashboard import actions, telemetry


class TestChatTransport(IsolatedAsyncioTestCase):
    async def test_real_request_uses_fixed_local_endpoint_and_demo_model(self):
        def handle(request):
            self.assertEqual(str(request.url), CHAT_URL)
            self.assertEqual(request.method, "POST")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "dashboard-demo")
            self.assertEqual(body["messages"], [{"role": "user", "content": "How many fingers?"}])
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "Ten fingers."}}],
                "usage": {"completion_tokens": 2},
            })
        reply = await send_chat("How many fingers?", transport=httpx.MockTransport(handle))
        self.assertEqual(reply["state"], "success")
        self.assertEqual(reply["answer"], "Ten fingers.")
        self.assertEqual(reply["completion_tokens"], 2)

    async def test_errors_do_not_expose_upstream_body(self):
        for status in (500, 503, 504, 302):
            with self.subTest(status=status):
                reply = await send_chat("question", transport=httpx.MockTransport(
                    lambda _: httpx.Response(status, content=b"SECRET raw prompt")))
                self.assertEqual(reply["state"], "http_error")
                self.assertEqual(reply["http_status"], status)
                self.assertNotIn("SECRET", repr(reply))

    async def test_invalid_or_oversized_reply_rejected(self):
        for body in (b"bad json", b"x" * 17000, b'{"choices": []}'):
            reply = await send_chat("question", transport=httpx.MockTransport(
                lambda _: httpx.Response(200, content=body)))
            self.assertEqual(reply["state"], "invalid_reply")

    async def test_network_and_timeout_results(self):
        for exc, state in ((httpx.ConnectError("private location"), "unreachable"),
                           (httpx.ReadTimeout("private details"), "timeout")):
            def failed(_):
                raise exc
            reply = await send_chat("question", transport=httpx.MockTransport(failed))
            self.assertEqual(reply["state"], state)
            self.assertNotIn("private", repr(reply))

    async def test_bounded_prompt(self):
        for value in ("", "  ", "x" * 501, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                await send_chat(value)


class TestInteractiveStall(TestCase):
    def controller(self):
        history = Mock()
        history.snapshot.return_value = {"health": "HEALTHY", "monitor_online": True}
        return actions.Actions(history, advanced=True, interactive=True)

    def test_waits_for_user_and_never_starts_hidden_request(self):
        c = self.controller()
        c.stall_threshold_seconds = 45
        with patch.object(actions, "wait_healthy"), patch.object(actions, "simulate") as simulate, patch.object(actions, "begin_stall") as hidden, patch.object(c, "await_alert", return_value={"alert_id": "id"}) as monitor, patch.object(actions, "restore"), patch.object(actions, "probe_generation"):
            c.start("silent_stall")
            try:
                end = time.monotonic() + 2
                while c.snapshot()["test"]["phase"] != "awaiting_chat" and time.monotonic() < end:
                    time.sleep(.01)
                self.assertEqual(c.snapshot()["test"]["phase"], "awaiting_chat")
                monitor.assert_not_called()
                hidden.assert_not_called()
                c.register_chat()
                c.worker.join(3)
                self.assertFalse(c.worker.is_alive())
                simulate.assert_called_once_with("silent_stall")
                monitor.assert_called_once_with("silent_stall", 70)
                self.assertTrue(c.snapshot()["test"]["chat_submitted_at"])
            finally:
                c.stop_event.set()
                c.worker.join(3)

    def test_register_rejects_chat_before_test_is_armed(self):
        c = self.controller()
        c.active = "silent_stall"
        c.test = {"phase": "running"}
        with self.assertRaises(RuntimeError):
            c.register_chat()

    def test_shutdown_before_submission_does_not_claim_detection(self):
        c = self.controller()
        with patch.object(actions, "wait_healthy"), patch.object(actions, "simulate"), patch.object(c, "await_alert") as alert, patch.object(actions, "restore"), patch.object(actions, "probe_generation"):
            c.start("silent_stall")
            end = time.monotonic() + 2
            while c.snapshot()["test"]["phase"] != "awaiting_chat" and time.monotonic() < end:
                time.sleep(.01)
            c.stop_event.set()
            c.worker.join(3)
            self.assertFalse(c.worker.is_alive())
            alert.assert_not_called()
            self.assertEqual(c.snapshot()["test"]["result"], "TEST_ERROR")
            self.assertTrue(c.snapshot()["test"]["restored_at"])

class TestIndependentMetrics(TestCase):
    def test_independent_metric_sampling_and_missing_data(self):
        reader = Mock(return_value={"running":1,"waiting":0,"tokens":4,"completed":0})
        t = telemetry.Telemetry(metrics_reader=reader)
        t.points.append({"t": telemetry.stamp(), "target": {"id":"a"*64,"status":"running","started_at":"2026-12-29T10:00:00Z"}})
        t.collect_metrics()
        self.assertEqual(t.snapshot()["metric_points"][-1]["metrics"]["running"], 1)
        reader.return_value = None
        t.collect_metrics()
        self.assertIsNone(t.snapshot()["metric_points"][-1]["metrics"])
        t.points.append({"t":telemetry.stamp(),"target":{"id":"a"*64,"status":"exited"}})
        t.collect_metrics()
        self.assertIsNone(t.snapshot()["metric_points"][-1]["metrics"])
        self.assertEqual(reader.call_count, 2)

    def test_container_start_time_distinguishes_same_id_restart(self):
        raw = "a"*64+"|running|false|0|268435456|0|2026-12-29T10:00:00.123456789Z"
        self.assertEqual(telemetry.parse_inspect(raw)["started_at"],"2026-12-29T10:00:00.123456789Z")
