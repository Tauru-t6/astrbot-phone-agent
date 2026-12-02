from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy.relay import relay_server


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
        task = relay_server.push_task({"message": "non-replayable"})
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
        task = relay_server.push_task({"message": "hello"})
        relay_server.poll_task("dev-1")
        self.assertTrue(relay_server.submit_result(task["id"], True, "ok", device_id="dev-1"))
        self.assertTrue(relay_server.submit_result(task["id"], True, "ok", device_id="dev-1"))
        self.assertFalse(relay_server.submit_result(task["id"], True, "ok", device_id="dev-2"))


if __name__ == "__main__":
    unittest.main()
