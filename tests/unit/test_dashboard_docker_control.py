import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dashboard import control


class TestDockerControl(unittest.TestCase):
    def test_fixed_command_and_cache(self):
        switch = control.DashboardControl()
        self.assertFalse(switch.read()["email"])
        with patch.object(control, "docker", side_effect=["true", "false", "false"]) as run:
            self.assertTrue(switch.set_email(True)["email"])
            self.assertTrue(switch.read()["email"])
            self.assertFalse(switch.refresh()["email"])
            self.assertFalse(switch.set_email(False)["email"])
            self.assertEqual([call.args[0][-1] for call in run.call_args_list], ["on", "read", "off"])
            for call in run.call_args_list:
                self.assertEqual(call.args[0][:-1], ["docker", "exec", "sidecar-monitor", "python", "-c", control.COMMAND])
                self.assertEqual(call.kwargs, {"timeout": 5})

    def test_failed_or_invalid_reply_clears_cache(self):
        switch = control.DashboardControl()
        with patch.object(control, "docker", return_value="true"):
            switch.set_email(True)
        for failure in (subprocess.TimeoutExpired("docker", 5), "unexpected"):
            kwargs = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
            with patch.object(control, "docker", **kwargs):
                with self.assertRaises(RuntimeError):
                    switch.refresh()
                self.assertFalse(switch.read()["email"])

    def test_invalid_switch_rejected_without_docker(self):
        with patch.object(control, "docker") as run:
            with self.assertRaises(ValueError):
                control.DashboardControl().set_email("true")
            run.assert_not_called()

    def test_container_command_locally(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "channels.json"
            command = control.COMMAND.replace(control.CONTROL_PATH, path.as_posix())
            env = dict(os.environ, ALERT_CHANNEL_CONTROL_FILE=str(path), ALERT_EMAIL_ENABLED="true")
            env["PYTHONPATH"] = str(root / "monitor")
            def run(mode, environment=env):
                return subprocess.run([sys.executable, "-c", command, mode], env=environment,
                                      capture_output=True, text=True, timeout=5)
            for mode, expected in (("read", "false"), ("on", "true"), ("read", "true"), ("off", "false")):
                result = run(mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)
            self.assertNotEqual(run("on", dict(env, ALERT_EMAIL_ENABLED="false")).returncode, 0)
            self.assertNotEqual(run("anything").returncode, 0)
            self.assertEqual(run("read").stdout.strip(), "false")

