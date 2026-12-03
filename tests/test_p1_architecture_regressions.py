from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy.relay import relay_server


COMMAND = json.dumps({"type": "command", "schema_version": 1, "command_id": "c-1", "action": "ping"})


class RelayAtomicPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_path = relay_server.STATE_PATH
        self._orig_state = relay_server._state
        relay_server.STATE_PATH = Path(self._tmp.name) / "relay_state.json"
        relay_server._state = {"tasks": [], "results": {}}

    def tearDown(self) -> None:
        relay_server.STATE_PATH = self._orig_path
        relay_server._state = self._orig_state
        self._tmp.cleanup()

    def test_push_task_write_failure_does_not_pollute_memory(self) -> None:
        with patch.object(relay_server, "_persist", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                relay_server.push_task({"message": "hello"})
        self.assertEqual(relay_server._state["tasks"], [])
        self.assertIsNone(relay_server.poll_task("dev-1"))

    def test_push_task_idempotency_key_deduplicates(self) -> None:
        first = relay_server.push_task({"message": "hello", "idempotency_key": "req-1"})
        second = relay_server.push_task({"message": "hello", "idempotency_key": "req-1"})
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(relay_server._state["tasks"]), 1)

    def test_unknown_status_survives_restart(self) -> None:
        # Targeted so the poll claims it; its free-text body is not replay-safe.
        task = relay_server.push_task({"message": "non-replayable", "target_device_id": "dev-1"})
        claimed = relay_server.poll_task("dev-1")
        self.assertIsNotNone(claimed)
        # Expire lease so non-replay-safe task becomes unknown
        relay_server._state["tasks"][0]["claimed_at"] = time.time() - relay_server.CLAIM_LEASE_SECONDS - 10
        self.assertIsNone(relay_server.poll_task("dev-2"))
        self.assertEqual(relay_server.get_result(task["id"])["status"], "unknown")
        # Reload from disk
        relay_server._state = {"tasks": [], "results": {}}
        relay_server._load()
        reloaded = relay_server.get_result(task["id"])
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded["status"], "unknown")

    def test_submit_result_is_idempotent_for_same_device(self) -> None:
        task = relay_server.push_task({"message": COMMAND})
        relay_server.poll_task("dev-1")
        self.assertTrue(relay_server.submit_result(task["id"], True, "ok", device_id="dev-1"))
        self.assertTrue(relay_server.submit_result(task["id"], True, "ok", device_id="dev-1"))
        self.assertFalse(relay_server.submit_result(task["id"], True, "ok", device_id="dev-2"))

    def test_untargeted_free_text_from_an_old_queue_is_never_claimed(self) -> None:
        # R12: queued by the previous version for the retired workflow.
        legacy = relay_server.push_task({"message": "帮我看看手机上有什么"})
        self.assertIsNone(relay_server.poll_task("personal-1"))
        self.assertEqual(relay_server.get_result(legacy["id"])["status"], "pending")
        # A structured command from the same old queue is still delivered.
        command = relay_server.push_task({"message": json.dumps(
            {"type": "command", "schema_version": 1, "command_id": "c-1", "action": "status"})})
        self.assertEqual(relay_server.poll_task("personal-1")["id"], command["id"])

    def test_push_task_same_key_different_content_is_refused(self) -> None:
        first = relay_server.push_task({"message": "hello", "idempotency_key": "cmd-1"})
        for changed in ({"message": "goodbye"}, {"target_device_id": "dev-2"}, {"message": "hello", "target_device_id": "dev-2"}):
            with self.subTest(changed=changed):
                with self.assertRaises(ValueError) as refused:
                    relay_server.push_task({"message": "hello", "idempotency_key": "cmd-1", **changed})
                self.assertEqual(str(refused.exception), "idempotency_key_conflict")
        # A true retry of the unchanged command still returns the original task.
        self.assertEqual(relay_server.push_task({"message": "hello", "idempotency_key": "cmd-1"})["id"], first["id"])
        self.assertEqual(len(relay_server._state["tasks"]), 1)


class SchedulerFreshnessTests(unittest.IsolatedAsyncioTestCase):
    """R10: a schedule starts only on a sample the phone took recently."""

    async def test_availability_uses_the_phone_sampling_time(self) -> None:
        import test_app_api as fixture

        module = fixture.module
        self.temp = tempfile.TemporaryDirectory()
        config = {"enabled": True, "control_backend": "app", "allowed_user_ids": "user",
                  "ui_task_allowed_packages": "com.android.settings"}
        for key in ("reminders_path", "app_state_path", "audit_log_path", "tasks_path", "policy_state_path",
                    "notification_path", "task_runs_path", "night_guard_state_path", "care_status_path",
                    "health_connect_path"):
            config[key] = str(Path(self.temp.name) / (key + ".json"))
        app = fixture.Quart("schedule-freshness-" + self.temp.name)
        context = types.SimpleNamespace(send_message=AsyncMock())
        context.register_web_api = lambda path, handler, methods, desc: app.add_url_rule(
            path, str(len(app.view_functions)), handler, methods=methods)
        with patch.object(module.PhoneAgentPlugin, "_warm_device_route"):
            plugin = module.PhoneAgentPlugin(context, config)
        try:
            response = await app.test_client().post("/astrbot_plugin_phone_agent/device/register",
                json={"device_id": "bot-1", "device_kind": "bot", "app_version": "0.6.0"})
            self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
            backend = plugin._devices.backend("bot-1")
            now = time.time()
            fresh = {"device_id": "bot-1", "reported_at": now, "received_at": now,
                     "shizuku_ready": True, "screen_interactive": True}
            cases = [
                ("fresh", fresh, True),
                ("sampled an hour ago, received now", {**fresh, "reported_at": now - 3600}, False),
                ("no sampling time", {key: value for key, value in fresh.items() if key != "reported_at"}, False),
                ("sampled in the future", {**fresh, "reported_at": now + 600}, False),
            ]
            # The library asks whether the row is available; nothing is offered,
            # so the tick never reaches the proposal step.
            offered = []
            plugin._task_library = types.SimpleNamespace(due=lambda now, available: offered.append(available(SCHEDULE_ROW)) or [])
            with patch.object(plugin, "_routines_enabled", return_value=True):
                for name, state, expected in cases:
                    with self.subTest(name=name):
                        backend.record_device_status(state)
                        await plugin._routine_tick(now=now)
                        self.assertEqual(offered[-1], expected)
        finally:
            await plugin.terminate()
            self.temp.cleanup()


SCHEDULE_ROW = {"device_id": "bot-1", "subject": "user", "device_role_revision": 1,
                "scope": {"package": "com.android.settings"}}


if __name__ == "__main__":
    unittest.main()
