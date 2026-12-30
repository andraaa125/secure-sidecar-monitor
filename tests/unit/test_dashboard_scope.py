"""Full demonstration scope: real local effects and clearly simulated hardware."""
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch, Mock

import httpx
from dashboard import actions


def iso():
    return datetime.now(timezone.utc).isoformat()


class TestFullScope(TestCase):
    def controller(self, expected, advanced=True):
        history = Mock()
        history.snapshot.side_effect = lambda: {
            "health": "HEALTHY", "monitor_online": True,
            "timeline": [{"kind": "alert", "failure_type": expected,
                          "timestamp": iso(), "alert_id": "expected-alert"}],
        }
        control = actions.Actions(history, advanced=advanced)
        control.stop_event.wait = Mock(return_value=False)
        return control

    def execute(self, controller, action):
        controller.start(action)
        controller.worker.join(3)
        self.assertFalse(controller.worker.is_alive())
        self.assertIsNone(controller.snapshot()["active"])
        return controller.snapshot()["test"]

    def test_all_required_scenarios_are_allowlisted(self):
        required = {"container_oom", "crash", "silent_stall", "unavailable",
                    "unresponsive", "restart", "recreate", "host_oom", "gpu_oom",
                    "cuda_error"}
        self.assertEqual(set(actions.ACTIONS), required | {"restore"})
        self.assertEqual(set(actions.EXPECTED_ALERT), required)

    def test_advanced_gating(self):
        controller = self.controller("HOST_OOM", advanced=False)
        for action in ("host_oom", "crash", "container_oom", "recreate"):
            with self.subTest(action=action), self.assertRaises(ValueError):
                controller.start(action)

    def test_hardware_errors_wait_for_real_alert_and_clear_mock_mode(self):
        for action, expected in (("host_oom", "HOST_OOM"), ("gpu_oom", "GPU_OOM"),
                                 ("cuda_error", "CUDA_ERROR")):
            with self.subTest(action=action):
                controller = self.controller(expected)
                with patch.object(actions,"wait_healthy"), patch.object(actions,"simulate") as simulate, patch.object(actions,"confirm_mock_generation_failure") as check, patch.object(actions,"restore") as restore, patch.object(actions,"probe_generation"):
                    test = self.execute(controller,action)
                simulate.assert_called_once_with(action)
                check.assert_called_once()
                restore.assert_called_once()
                self.assertTrue(test["simulated"])
                self.assertTrue(test["generation_failure_verified"])
                self.assertEqual(test["alert_id"],"expected-alert")
                self.assertEqual(test["result"],"TEST_COMPLETED")

    def test_hardware_mock_http_status_is_verified(self):
        with patch.object(actions,"client") as client:
            response = client.return_value.__enter__.return_value.post.return_value
            response.status_code = 500
            actions.confirm_mock_generation_failure()
            response.status_code = 200
            with self.assertRaises(RuntimeError):
                actions.confirm_mock_generation_failure()

    def test_missing_hardware_alert_is_not_a_pass(self):
        controller = self.controller("GPU_OOM")
        with patch.object(actions,"wait_healthy"), patch.object(actions,"simulate"), patch.object(actions,"confirm_mock_generation_failure"), patch.object(controller,"await_alert",return_value=None), patch.object(actions,"restore") as restore, patch.object(actions,"probe_generation"):
            test = self.execute(controller,"gpu_oom")
        restore.assert_called_once()
        self.assertTrue(test["simulated"])
        self.assertEqual(test["result"],"TEST_ERROR")
        self.assertIsNone(test["alert_id"])

    def test_unresponsive_uses_actual_timeout(self):
        with patch.object(actions,"client") as client:
            get = client.return_value.__enter__.return_value.get
            get.side_effect = httpx.ReadTimeout("timeout")
            actions.confirm_unresponsive()
            get.side_effect = None
            get.return_value.status_code = 200
            with self.assertRaises(RuntimeError):
                actions.confirm_unresponsive()

    def test_unresponsive_restores_after_matching_alert(self):
        controller = self.controller("SERVICE_UNRESPONSIVE")
        with patch.object(actions,"wait_healthy"), patch.object(actions,"simulate") as simulate, patch.object(actions,"confirm_unresponsive") as timeout, patch.object(actions,"restore") as restore, patch.object(actions,"probe_generation"):
            test = self.execute(controller,"unresponsive")
        simulate.assert_called_once_with("unresponsive")
        timeout.assert_called_once()
        restore.assert_called_once()
        self.assertEqual(test["result"],"TEST_COMPLETED")

    def test_restart_same_identity_changed_start_time(self):
        before = {"id":"a"*64,"started_at":"2026-12-29T10:00:00Z"}
        after = {**before,"started_at":"2026-12-29T10:01:00Z"}
        with patch.object(actions,"container_identity",side_effect=[before,after]), patch.object(actions,"docker",return_value="268435456:268435456") as docker, patch.object(actions,"running",return_value=True):
            result = actions.change_lifecycle("restart",True)
        self.assertEqual(result,{"before":before,"after":after})
        docker.assert_any_call(actions.COMPOSE+["restart","mock-vllm"],timeout=45)

    def test_restart_refuses_allocator(self):
        with patch.object(actions,"docker",return_value="67108864:67108864") as docker:
            with self.assertRaises(RuntimeError):
                actions.change_lifecycle("restart",True)
        self.assertEqual(docker.call_count,1)

    def test_recreation_requires_new_identity(self):
        before = {"id":"a"*64,"started_at":"2026-12-29T10:00:00Z"}
        after = {"id":"b"*64,"started_at":"2026-12-29T10:01:00Z"}
        with patch.object(actions,"container_identity",side_effect=[before,after]), patch.object(actions,"docker") as docker, patch.object(actions,"running",return_value=True):
            result = actions.change_lifecycle("recreate",True)
        self.assertEqual(result["after"],after)
        docker.assert_called_once_with(actions.CRASH_COMPOSE+["up","-d","--no-deps","--force-recreate","mock-vllm"],timeout=45)
        with patch.object(actions,"container_identity",side_effect=[before,before]), patch.object(actions,"docker"), patch.object(actions,"running",return_value=True):
            with self.assertRaises(RuntimeError):
                actions.change_lifecycle("recreate", True)

    def test_lifecycle_does_not_restart_the_service_twice(self):
        evidence = {"before":{"id":"a"*64,"started_at":"2026-12-29T10:00:00Z"},
                    "after":{"id":"b"*64,"started_at":"2026-12-29T10:01:00Z"}}
        for action in ("restart","recreate"):
            with self.subTest(action=action):
                controller = self.controller("CONTAINER_RESTART")
                with patch.object(actions,"wait_healthy"),patch.object(actions,"change_lifecycle",return_value=evidence) as lifecycle, patch.object(actions,"restore") as restore,patch.object(actions,"probe_generation") as generation:
                    test = self.execute(controller,action)
                lifecycle.assert_called_once_with(action,True)
                restore.assert_not_called()
                generation.assert_called_once()
                self.assertEqual(test["result"],"TEST_COMPLETED")
                self.assertEqual(test["lifecycle"],evidence)
