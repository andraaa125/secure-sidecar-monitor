"""Apply the dashboard's small, guarded integration to the existing repository."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
delivery = ROOT / "monitor/alert_delivery.py"
dockerfile = ROOT / "monitor/Dockerfile"
gitignore = ROOT / ".gitignore"

source = delivery.read_text(encoding="utf-8-sig")
docker = dockerfile.read_text(encoding="utf-8-sig")
ignore = gitignore.read_text(encoding="utf-8-sig")

patches = [
    (
        "from delivery_config import DeliveryConfig, ChannelName\n",
        "from delivery_config import DeliveryConfig, ChannelName\n"
        "from delivery_control import ChannelControl\n",
    ),
    (
        '    STOPPED = "STOPPED"\n',
        '    STOPPED = "STOPPED"\n    DISABLED = "DISABLED"\n',
    ),
    (
        "        self.config = config\n",
        "        self.config = config\n"
        "        self.channel_control = ChannelControl.from_env()\n",
    ),
    (
        "                    outcomes[name] = QueueStatus.STOPPED\n\n"
        "                else:\n",
        "                    outcomes[name] = QueueStatus.STOPPED\n\n"
        "                elif not self.channel_control.enabled(name.value):\n"
        "                    outcomes[name] = QueueStatus.DISABLED\n"
        "                else:\n",
    ),
    (
        "            try:\n\n"
        "                result = channel.send(alert)\n",
        "            if not self.channel_control.enabled(name.value):\n"
        "                self.log_undelivered(name, alert, \"CHANNEL_DISABLED\")\n"
        "                return\n\n"
        "            try:\n\n"
        "                result = channel.send(alert)\n",
    ),
]

if "from delivery_control import ChannelControl" in source:
    raise SystemExit("Dashboard delivery integration already exists; no changes made.")

for old, new in patches:
    if source.count(old) != 1:
        raise SystemExit("Unexpected alert_delivery.py. No changes applied.")
    source = source.replace(old, new, 1)

if docker.count("alert_delivery.py") != 1 or "delivery_control.py" in docker:
    raise SystemExit("Unexpected monitor Dockerfile. No changes applied.")

docker = docker.replace("alert_delivery.py", "alert_delivery.py delivery_control.py", 1)

if "runtime/" not in ignore.splitlines():
    ignore = ignore.rstrip() + "\n\n# Local dashboard state\nruntime/\n"

compile(source, str(delivery), "exec")

# All exact-match and syntax checks occur before modifying existing files.
delivery.write_text(source, encoding="utf-8")
dockerfile.write_text(docker, encoding="utf-8")
gitignore.write_text(ignore, encoding="utf-8")

print("Dashboard delivery integration installed.")
