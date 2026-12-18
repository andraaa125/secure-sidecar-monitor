"""Persist only validated operational alerts and fixed local demo events."""
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "monitor") not in sys.path:
    sys.path.insert(0, str(ROOT / "monitor"))

from alert_model import Alert  # Existing strict seven-field contract.
from pydantic import ValidationError

LIMIT = 500
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
HEALTH = re.compile(r"\| (?:INFO|WARNING) \| Health status: (HEALTHY|UNHEALTHY|TIMEOUT|UNREACHABLE)(?: \| HTTP \d{3})?$")
QUEUE = re.compile(rf"\| (?:INFO|WARNING) \| Delivery queue status: (QUEUED|QUEUE_FULL|STOPPED|DISABLED) \| Channel: (email|sms) \| Alert ID: ({UUID})$")
ATTEMPT = re.compile(rf"\| INFO \| Delivery attempt: ([1-5]) \| Channel: (email|sms) \| Alert ID: ({UUID}) \| Result: (DELIVERED|TRANSIENT_FAILURE|PERMANENT_FAILURE)$")
UNDELIVERED = re.compile(rf"\| WARNING \| Undelivered alert \| Channel: (email|sms) \| Alert ID: ({UUID}) \| Status: (UNDELIVERED_SHUTDOWN|CHANNEL_DISABLED|PERMANENT_FAILURE|RETRY_EXHAUSTED)$")


def now():
    return datetime.now(timezone.utc).isoformat()


class History:

    def __init__(self, path: Path):
        self.lock = RLock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.health = "UNKNOWN"
        self.monitor_online = False
        with self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS alerts (
                    id TEXT PRIMARY KEY, ts TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT 'NOT_REQUESTED',
                    email_time TEXT NOT NULL DEFAULT '',
                    sms TEXT NOT NULL DEFAULT 'NOT_REQUESTED',
                    sms_time TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY, ts TEXT NOT NULL,
                    label TEXT NOT NULL, state TEXT NOT NULL
                );
            """)

    def set_online(self, online):
        with self.lock:
            self.monitor_online = online
            if not online:
                self.health = "UNKNOWN"

    def event(self, label, state, stamp=None, key=None):
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?)",
                (key or str(uuid4()), stamp or now(), label, state),
            )
            self.prune()

    def prune(self):
        for table in ("alerts", "events"):
            self.db.execute(
                f"DELETE FROM {table} WHERE id IN "
                f"(SELECT id FROM {table} ORDER BY ts DESC LIMIT -1 OFFSET ?)",
                (LIMIT,),
            )

    def update_delivery(self, stamp, channel, alert_id, result):
        # Column names are chosen exclusively from this fixed allowlist.
        if channel not in ("email", "sms"):
            return
        with self.lock, self.db:
            self.db.execute(
                f"UPDATE alerts SET {channel}=?, {channel}_time=? "
                f"WHERE id=? AND {channel}_time<=?",
                (result, stamp, alert_id, stamp),
            )

    def ingest(self, line):
        if len(line) > 8192:
            return
        stamp, separator, message = line.partition(" ")
        if not separator:
            return
        try:
            timestamp = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                return
        except ValueError:
            return
        # Preserve Docker's original timestamp for ordering replayed delivery events.
        health = HEALTH.search(message)
        if health:
            with self.lock:
                self.health = health.group(1)
            return

        prefix = " | INFO | Structured alert: "
        if prefix in message:
            value = message.split(prefix, 1)[1]
            try:
                alert = Alert.model_validate_json(value)
            except (ValidationError, ValueError):
                return
            with self.lock, self.db:
                self.db.execute(
                    "INSERT OR IGNORE INTO alerts(id, ts, payload) VALUES (?, ?, ?)",
                    (
                        str(alert.alert_id),
                        alert.timestamp.isoformat(),
                        alert.to_json(),
                    ),
                )
                self.prune()
            return

        queue = QUEUE.search(message)
        if queue:
            status, channel, identifier = queue.groups()
            self.update_delivery(stamp, channel, identifier, status)
            return

        attempt = ATTEMPT.search(message)
        if attempt:
            _, channel, identifier, status = attempt.groups()
            self.update_delivery(stamp, channel, identifier, status)
            return

        undelivered = UNDELIVERED.search(message)
        if undelivered:
            channel, identifier, status = undelivered.groups()
            self.update_delivery(stamp, channel, identifier, status)
            return

        if message.endswith(" | INFO | Service recovered."):
            self.event("Service recovered", "RECOVERED", timestamp.isoformat(), stamp + "-recovery")
        elif message.endswith(" | INFO | Silent stall observation cleared."):
            self.event("Silent stall observation cleared", "RECOVERED", timestamp.isoformat(), stamp + "-stall")

    def snapshot(self):
        with self.lock:
            rows = self.db.execute(
                "SELECT payload, email, sms FROM alerts ORDER BY ts DESC LIMIT ?",
                (LIMIT,),
            ).fetchall()

            alerts = []
            for row in rows:
                try:
                    alert = Alert.model_validate_json(row["payload"])
                except (ValidationError, ValueError):
                    continue
                alerts.append({
                    "kind": "alert",
                    **json.loads(alert.to_json()),
                    "email_status": row["email"],
                    "sms_status": row["sms"],
                })

            events = [{
                "kind": "event",
                "timestamp": row["ts"],
                "label": row["label"],
                "state": row["state"],
                "id": row["id"],
            } for row in self.db.execute(
                "SELECT * FROM events ORDER BY ts DESC LIMIT ?", (LIMIT,)
            )]

            timeline = sorted(
                alerts + events,
                key=lambda item: datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00")),
                reverse=True,
            )[:LIMIT]

            return {
                "monitor_online": self.monitor_online,
                "health": self.health if self.monitor_online else "UNKNOWN",
                "total": len(alerts),
                "critical": sum(item["severity"] == "CRITICAL" for item in alerts),
                "email_accepted": sum(item["email_status"] == "DELIVERED" for item in alerts),
                "timeline": timeline,
            }

    def close(self):
        with self.lock:
            self.db.close()
