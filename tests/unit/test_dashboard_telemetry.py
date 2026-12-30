"""Read-only telemetry parser and bounded OOM workflow tests (no Docker required)."""
import json
from datetime import datetime, timezone
from threading import Event
from unittest import TestCase
from unittest.mock import patch, Mock

from dashboard import actions
from dashboard.telemetry import (
    MIB, OOM_LIMIT, TARGET, MONITOR, INSPECT, Telemetry,
    parse_inspect, parse_stats, parse_oom_samples, parse_metrics,
)

A = "a" * 64
B = "b" * 64
C = "c" * 64
STAMP = "2026-12-27T20:00:00.123456789Z"


def state(identifier=A, status="running", oom=False, cap=256*MIB, exit_code=0):
    return f"{identifier}|{status}|{str(oom).lower()}|{exit_code}|{cap}|0"


class TestDashboardTelemetry(TestCase):
    def test_inspection_is_explicit(self):
        value = parse_inspect(state(status="exited", oom=True, cap=OOM_LIMIT, exit_code=137))
        self.assertTrue(value["oom_killed"])
        self.assertEqual(value["exit_code"], 137)
        self.assertEqual(value["limit_bytes"], OOM_LIMIT)

    def test_invalid_container_identifier_rejected(self):
        with self.assertRaises(ValueError):
            parse_inspect(state(identifier="unexpected"))

    def test_stats_use_measured_values(self):
        states = {TARGET: parse_inspect(state()), MONITOR: parse_inspect(state(B, cap=128*MIB))}
        raw = "\n".join(json.dumps(x) for x in [
            {"ID": A[:12], "MemUsage": "32MiB / 256MiB", "CPUPerc": "0.73%"},
            {"ID": B[:12], "MemUsage": "40MiB / 128MiB", "CPUPerc": "1.25%"},
        ])
        result = parse_stats(raw, states)
        self.assertEqual(result[TARGET]["memory_pct"], 12.5)
        self.assertEqual(result[MONITOR]["cpu_pct"], 1.25)
        self.assertEqual(result[MONITOR]["memory_bytes"], 40*MIB)

    def test_stopped_or_unknown_data_not_fabricated_as_zero(self):
        states = {TARGET: parse_inspect(state(status="exited")), MONITOR: None}
        raw = json.dumps({"ID": A[:12], "MemUsage": "0B / 0B", "CPUPerc": "0.00%"})
        self.assertEqual(parse_stats(raw, states), {})
        self.assertEqual(parse_stats("not-json", states), {})

    def test_invalid_cpu_not_accepted(self):
        states = {TARGET: parse_inspect(state())}
        raw = json.dumps({"ID": A[:12], "MemUsage": "32MiB / 256MiB", "CPUPerc": "NaN%"})
        self.assertEqual(parse_stats(raw, states), {})

    def test_oom_samples_only_fixed_numeric_records(self):
        raw = "\n".join([
            STAMP+" CGROUP_SAMPLE used=62914560 limit=67108864",
            STAMP+" CGROUP_SAMPLE used=123 limit=99999",
            STAMP+" confidential test marker",
            STAMP+" CGROUP_SAMPLE used=123 limit=67108864 unrelated",
        ])
        result = parse_oom_samples(raw)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["pct"], 93.75)
        self.assertEqual(result[0]["used_bytes"], 60*MIB)

    def test_metrics_only_allowlisted_numeric_fields(self):
        raw = """vllm:num_requests_running 1.0
vllm:num_requests_waiting 0.0
vllm:generation_tokens_total 12.0
vllm:request_success_total 2.0
other{label="private prompt"} 9
"""
        self.assertEqual(parse_metrics(raw), {"running":1.0,"waiting":0.0,"tokens":12.0,"completed":2.0})
        self.assertIsNone(parse_metrics(raw.replace("12.0","NaN")))

    def test_sampler_and_oom_result_survive_container_replacement(self):
        target_id = A
        def docker_runner(args, timeout):
            if args[:2] == ["docker","inspect"]:
                return state(target_id, cap=OOM_LIMIT) if args[-1]==TARGET else state(B,cap=128*MIB)
            if args[:2] == ["docker","stats"]:
                return json.dumps({"ID":target_id[:12],"MemUsage":"60MiB / 64MiB","CPUPerc":"0.9%"})
            if args[:2] == ["docker","logs"]:
                return STAMP+" CGROUP_SAMPLE used=62914560 limit=67108864"
            raise AssertionError("Unexpected Docker command")
        telemetry = Telemetry(runner=docker_runner, metrics_reader=lambda: {"running":1,"waiting":0,"tokens":7,"completed":0})
        telemetry.start_oom(A)
        telemetry.collect()
        self.assertEqual(telemetry.snapshot()["points"][-1]["target_stats"]["memory_pct"],93.75)
        self.assertEqual(telemetry.baseline()["id"], A)
        telemetry.confirm_oom(A,137)
        target_id = C
        telemetry.collect()
        evidence = telemetry.snapshot()["oom"]
        self.assertTrue(evidence["confirmed"])
        self.assertEqual(evidence["exit_code"],137)
        self.assertEqual(evidence["id"],A)
        self.assertEqual(evidence["samples"][0]["used_bytes"],60*MIB)
        self.assertEqual(telemetry.snapshot()["points"][-1]["target"]["id"],C)

    def test_sampler_reports_gaps_on_docker_error(self):
        telemetry = Telemetry(runner=Mock(side_effect=RuntimeError),metrics_reader=Mock())
        telemetry.collect()
        sample = telemetry.snapshot()["points"][-1]
        self.assertIsNone(sample["target"])
        self.assertIsNone(sample["target_stats"])
        self.assertIsNone(sample["metrics"])
        telemetry.metrics_reader.assert_not_called()


class TestControlledOOMWorkflow(TestCase):
    def test_allocator_never_started_without_exact_limits(self):
        calls = []
        def runner(args, timeout=30):
            calls.append(args)
            if args[:2] == ["docker", "inspect"]:
                return A if "{{.Id}}" in args else "268435456:268435456"
            return ""
        with patch.object(actions,"docker",side_effect=runner), patch.object(actions,"wait_healthy"):
            with self.assertRaises(RuntimeError):
                actions.container_oom(Event(), Mock())
        self.assertFalse(any(c[:2]==["docker","start"] for c in calls))

    def test_oom_evidence_captured_before_restore(self):
        calls=[]
        telemetry=Mock()
        stop=Mock()
        stop.is_set.return_value=False
        def runner(args, timeout=30):
            calls.append(args)
            if args[:2]==["docker","inspect"]:
                if "{{.Id}}" in args: return A
                if "{{.HostConfig.Memory}}:{{.HostConfig.MemorySwap}}" in args: return "67108864:67108864"
                return "false:true:137"
            return ""
        with patch.object(actions,"docker",side_effect=runner), patch.object(actions,"wait_healthy"):
            actions.container_oom(stop,telemetry)
        telemetry.start_oom.assert_called_once_with(A)
        telemetry.confirm_oom.assert_called_once_with(A,137)
        self.assertIn(["docker","start",A],calls)
        self.assertIn("--force-recreate",calls[-1])

    def test_allocator_records_failure_if_no_oom_kill(self):
        stop=Mock()
        stop.is_set.return_value=False
        telemetry=Mock()
        def runner(args,timeout=30):
            if args[:2]==["docker","inspect"]:
                if "{{.Id}}" in args: return A
                if "{{.HostConfig.Memory}}:{{.HostConfig.MemorySwap}}" in args: return "67108864:67108864"
                return "false:false:1"
            return ""
        with patch.object(actions,"docker",side_effect=runner), patch.object(actions,"wait_healthy"):
            with self.assertRaises(RuntimeError):
                actions.container_oom(stop,telemetry)
        telemetry.confirm_oom.assert_not_called()
