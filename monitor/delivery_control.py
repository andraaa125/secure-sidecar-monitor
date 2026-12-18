"""Read-only, fail-closed notification switch for the local demo dashboard."""
import json
import os
from pathlib import Path


class ChannelControl:

    def __init__(self, path: str | None = None):
        self.path = Path(path) if path else None

    @classmethod
    def from_env(cls):
        return cls(os.getenv("ALERT_CHANNEL_CONTROL_FILE"))

    def enabled(self, name: str) -> bool:
        # Normal deployments retain their original delivery configuration.
        if self.path is None:
            return True

        # Demo control can enable only supported, already-configured channels.
        if name not in ("email", "sms"):
            return False

        try:
            with self.path.open("rb") as file:
                content = file.read(513)

            if len(content) > 512:
                return False

            settings = json.loads(content)

            if (
                type(settings) is not dict
                or set(settings) != {"schema_version", "email", "sms"}
                or type(settings["schema_version"]) is not int
                or settings["schema_version"] != 1
                or type(settings["email"]) is not bool
                or type(settings["sms"]) is not bool
            ):
                return False

            return settings[name]

        except (OSError, ValueError, RecursionError):
            return False
