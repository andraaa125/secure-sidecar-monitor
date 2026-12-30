"""Regression coverage for independent alert matching and bounded demo recovery."""
from datetime import datetime, timezone, timedelta
from unittest import TestCase
from unittest.mock import Mock, patch
from threading import Event

import httpx
from dashboard import actions, telemetry


def iso(offset=0):
    return (datetime.now(timezone.utc)+timedelta(seconds=offset)).isoformat()


class TestRecovery(TestCase):
    def make_controller(self, expected):
        history=Mock()
        history.snapshot.side_effect=lambda: dict(
            health="HEALTHY",monitor_online=True,
            timeline=[dict(kind="alert",failure_type=expected,timestamp=iso(),alert_id="test-alert")] if expected else [])
        controller=actions.Actions(history,advanced=True)
        controller.stop_event.wait=Mock(return_value=False)
        return controller,history

    def execute(self, controller, action):
        controller.start(action)
        controller.worker.join(3)
        self.assertFalse(controller.worker.is_alive())
        self.assertIsNone(controller.snapshot()["active"])
        return controller.snapshot()["test"]

    def test_real_crash_is_detected_before_recovery_and_probe(self):
        controller,history=self.make_controller("SERVICE_CRASH")
        order=[]
        with patch.object(actions,"wait_healthy"), patch.object(actions,"crash",side_effect=lambda:order.append("crash")), patch.object(actions,"restore",side_effect=lambda *_:order.append("restore")), patch.object(actions,"probe_generation",side_effect=lambda:order.append("generation")):
            test=self.execute(controller,"crash")
        self.assertEqual(order,["crash","restore","generation"])
        self.assertEqual(test["result"],"TEST_COMPLETED")
        self.assertEqual(test["alert_id"],"test-alert")
        self.assertTrue(test["restored_at"])
        self.assertLessEqual(test["detected_at"],test["recovery_started_at"])
        history.event.assert_any_call("Target recovery verified","RECOVERED")

    def test_oom_recovery_only_once(self):
        controller,history=self.make_controller("CONTAINER_OOM")
        def allocator(stop, sampler, on_fault=None, recover=True, progress=None):
            self.assertFalse(recover)
            on_fault()
        with patch.object(actions,"wait_healthy"),patch.object(actions,"container_oom",side_effect=allocator),patch.object(actions,"restore") as restore,patch.object(actions,"probe_generation"):
            test=self.execute(controller,"container_oom")
        restore.assert_called_once()
        self.assertEqual(test["result"],"TEST_COMPLETED")

    def test_missing_alert_does_not_prevent_recovery_or_claim_success(self):
        controller,history=self.make_controller(None)
        with patch.object(actions,"wait_healthy"),patch.object(actions,"crash"),patch.object(controller,"await_alert",return_value=None),patch.object(actions,"restore") as restore,patch.object(actions,"probe_generation"):
            test=self.execute(controller,"crash")
        restore.assert_called_once()
        self.assertEqual(test["result"],"TEST_ERROR")
        self.assertIsNotNone(test["restored_at"])
        self.assertIsNone(test["alert_id"])

    def test_recovery_failure_never_reports_verified(self):
        controller,history=self.make_controller("SERVICE_CRASH")
        with patch.object(actions,"wait_healthy"),patch.object(actions,"crash"),patch.object(actions,"restore",side_effect=RuntimeError),patch.object(actions,"probe_generation") as probe:
            test=self.execute(controller,"crash")
        self.assertEqual(test["phase"],"failed")
        self.assertTrue(test["recovery_error"])
        self.assertIsNone(test["restored_at"])
        probe.assert_not_called()
        self.assertFalse(any(c.args[:2]==("Target recovery verified","RECOVERED") for c in history.event.call_args_list))

    def test_generation_failure_is_not_recovery(self):
        controller,_=self.make_controller("SERVICE_CRASH")
        with patch.object(actions,"wait_healthy"),patch.object(actions,"crash"),patch.object(actions,"restore"),patch.object(actions,"probe_generation",side_effect=RuntimeError):
            test=self.execute(controller,"crash")
        self.assertEqual(test["phase"],"failed")
        self.assertIsNone(test["restored_at"])

    def test_matching_excludes_past_wrong_type_and_test_events(self):
        now=iso()
        data={"timeline":[
            dict(kind="alert",failure_type="CONTAINER_OOM",timestamp=iso(-10),alert_id="old"),
            dict(kind="event",failure_type="CONTAINER_OOM",timestamp=iso(2),alert_id="event"),
            dict(kind="alert",failure_type="SERVICE_CRASH",timestamp=iso(3),alert_id="wrong"),
            dict(kind="alert",failure_type="CONTAINER_OOM",timestamp=iso(4),alert_id="right"),
        ]}
        self.assertEqual(actions.matched_alert(data,"CONTAINER_OOM",now)["alert_id"],"right")

    def test_health_check_reports_actual_http_status_and_no_fake_latency(self):
        with patch.object(telemetry.httpx,"Client") as cls:
            client=cls.return_value.__enter__.return_value
            client.get.return_value=httpx.Response(503)
            self.assertEqual(telemetry.read_health()["code"],503)
            client.get.side_effect=httpx.ConnectError("unreachable")
            point=telemetry.read_health()
            self.assertEqual(point["state"],"unreachable")
            self.assertIsNone(point["code"])
            self.assertIsNone(point["latency_ms"])

    def test_recovery_does_not_restart_the_memory_allocator(self):
        with patch.object(actions,"docker",return_value="67108864:67108864"),patch.object(actions,"recreate_normal") as recreate,patch.object(actions,"running") as running:
            actions.restore(True)
        recreate.assert_called_once_with(True)
        running.assert_not_called()
