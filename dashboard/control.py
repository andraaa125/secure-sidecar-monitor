"""Local demo switches via a fixed Docker exec command; no host bind mount."""
from threading import Lock
import subprocess

from dashboard.actions import docker

CONTROL_PATH = "/tmp/dashboard-control.json"

# Executed as the existing non-root container user. Only a fixed boolean is accepted.
COMMAND = '''
import json, os, sys, tempfile
from pathlib import Path
from delivery_control import ChannelControl
path = Path("/tmp/dashboard-control.json")
mode = sys.argv[1]
if (os.getenv("ALERT_CHANNEL_CONTROL_FILE") != str(path)
        or os.getenv("ALERT_EMAIL_ENABLED") != "true"
        or mode not in ("read", "on", "off")):
    raise SystemExit(1)
if mode != "read":
    data = {"schema_version": 1, "email": mode == "on", "sms": False}
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent,
                                     prefix="dashboard-control-", delete=False) as file:
        temporary = file.name
        json.dump(data, file)
    try:
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
print("true" if ChannelControl(str(path)).enabled("email") else "false")
'''


class DashboardControl:
    def __init__(self):
        self.lock = Lock()
        self._data = self.defaults()

    @staticmethod
    def defaults():
        return {"schema_version": 1, "email": False, "sms": False}

    def read(self):
        with self.lock:
            return self._data.copy()

    def clear(self):
        with self.lock:
            self._data = self.defaults()

    def _run(self, mode):
        with self.lock:
            try:
                output = docker([
                    "docker", "exec", "sidecar-monitor", "python", "-c", COMMAND, mode
                ], timeout=5)
                if output not in ("true", "false"):
                    raise RuntimeError("Invalid control response")
                enabled = output == "true"
                if mode != "read" and enabled != (mode == "on"):
                    raise RuntimeError("Switch did not change")
                self._data = self.defaults()
                self._data["email"] = enabled
                return self._data.copy()
            except (OSError, subprocess.SubprocessError, RuntimeError):
                self._data = self.defaults()
                raise RuntimeError("Monitor notification switch unavailable") from None

    def refresh(self):
        return self._run("read")

    def set_email(self, enabled: bool):
        if type(enabled) is not bool:
            raise ValueError("Invalid switch value")
        return self._run("on" if enabled else "off")


if __name__ == "__main__":
    try:
        DashboardControl().set_email(False)
        print("Email notifications disabled.")
    except RuntimeError:
        print("Could not confirm email is disabled. Check the monitor.")
        raise SystemExit(1) from None
