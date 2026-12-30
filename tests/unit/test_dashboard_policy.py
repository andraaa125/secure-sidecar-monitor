"""Configuration and threshold behavior tests; no Docker or SMTP required."""
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch, Mock

from dashboard import policy, actions

class TestDashboardPolicy(TestCase):
    def test_strict_valid_range(self):
        for value in (30,45,60):
            self.assertTrue(policy.valid_stall(value))
        for value in (True,False,29,61,"45",45.0,None):
            self.assertFalse(policy.valid_stall(value))

    def test_inspect_only_accepts_confirmed_running_value(self):
        self.assertEqual(policy.parse_stall("true|control;email;stall=45;"),45)
        for value in ("false|stall=45;","true|stall=45;stall=60;","true|stall=61;","true|","true|stall=abc;"):
            self.assertIsNone(policy.parse_stall(value))

    def test_recreate_only_monitor_with_fixed_configuration(self):
        with patch.object(policy,"docker",side_effect=["","true|stall=60;"]) as docker:
            self.assertEqual(policy.recreate_monitor(60,True),60)
        cmd=docker.call_args_list[0].args[0]
        self.assertEqual(cmd[-5:],["up","-d","--no-deps","--force-recreate","monitor"])
        self.assertIn("docker-compose.host-oom-test.yml",cmd)
        self.assertNotIn("--build",cmd)
        self.assertEqual(docker.call_args_list[0].kwargs["env"]["STALL_THRESHOLD_SECONDS"],"60")

    def test_unverified_policy_not_accepted(self):
        with patch.object(policy,"docker",side_effect=["","true|stall=30;"]):
            with self.assertRaises(RuntimeError):
                policy.recreate_monitor(60,True)
        with patch.object(policy,"docker") as docker:
            with self.assertRaises(ValueError):
                policy.recreate_monitor(100,True)
            docker.assert_not_called()

    def test_stall_action_waits_for_configured_threshold(self):
        history=Mock()
        history.snapshot.return_value={"health":"HEALTHY","monitor_online":True}
        control=actions.Actions(history,advanced=True)
        control.stall_threshold_seconds=60
        worker=Mock()
        with patch.object(actions,"wait_healthy"),patch.object(actions,"begin_stall",return_value=worker),patch.object(control,"await_alert",return_value={"alert_id":"test"}) as await_alert,patch.object(actions,"restore"),patch.object(actions,"probe_generation"):
            control.start("silent_stall")
            control.worker.join(3)
        await_alert.assert_called_once_with("silent_stall",85)
        self.assertTrue(control.snapshot()["test"]["restored_at"])
        self.assertEqual(control.snapshot()["test"]["stall_threshold_seconds"],60)
