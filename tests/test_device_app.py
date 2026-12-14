import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


PLUGIN_DIR = Path(__file__).parents[1]
logger_stub = types.SimpleNamespace(debug=lambda *args, **kwargs: None,
                                    info=lambda *args, **kwargs: None,
                                    warning=lambda *args, **kwargs: None,
                                    error=lambda *args, **kwargs: None)
astrbot_module = types.ModuleType("astrbot")
astrbot_api = types.ModuleType("astrbot.api")
astrbot_api.logger = logger_stub
sys.modules.setdefault("astrbot", astrbot_module)
sys.modules.setdefault("astrbot.api", astrbot_api)
SPEC = importlib.util.spec_from_file_location("device_app_test", PLUGIN_DIR / "device_app.py")
device_app = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(device_app)


class RecordingAudit:
    def __init__(self):
        self.events = []

    def __call__(self, operation, **fields):
        self.events.append((operation, fields))


class FakeConfig(dict):
    def __init__(self, **values):
        super().__init__(**values)

    def get(self, key, default=None):
        return super().get(key, default)


class EnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.backend = device_app.DeviceAppBackend(FakeConfig(app_shared_token="t"), RecordingAudit())

    def test_default_state_is_under_managed_plugin_data_directory(self):
        expected = Path("data/plugin_data/astrbot_plugin_phone_agent/phone_agent_app_state.json")
        self.assertEqual(self.backend._timeline_path(), expected)

    def test_envelope_shape_and_idempotent_id(self):
        envelope = self.backend.build_envelope("open_app", {"package": "tv.danmaku.bili"})
        self.assertEqual(envelope["type"], "command")
        self.assertEqual(envelope["schema_version"], device_app.COMMAND_SCHEMA_VERSION)
        self.assertTrue(envelope["command_id"].startswith("c-"))
        self.assertEqual(envelope["action"], "open_app")
        self.assertEqual(envelope["args"], {"package": "tv.danmaku.bili"})
        self.assertFalse(envelope["dangerous"])

    def test_dangerous_actions_flagged(self):
        for action in ("location", "close_app", "suspend_app", "suspend_video_apps", "send_notification"):
            envelope = self.backend.build_envelope(action, {})
            self.assertTrue(envelope["dangerous"], action)

    def test_unknown_action_rejected(self):
        result = self.backend.execute("format_device", {})
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "unsupported_action")

    def test_none_args_stripped(self):
        envelope = self.backend.build_envelope("open_app", {"package": "a.b", "minutes": None})
        self.assertEqual(envelope["args"], {"package": "a.b"})


class RegisterTests(unittest.TestCase):
    def setUp(self):
        self.audit = RecordingAudit()
        self.backend = device_app.DeviceAppBackend(FakeConfig(app_shared_token="secret"), self.audit)

    def test_register_stores_endpoint(self):
        result = self.backend.register({
            "device_id": "phone-abcd1234",
            "base_url": "http://phone-tailnet.example:8260",
            "app_version": "0.1.0",
        })
        self.assertTrue(result["success"])
        self.assertEqual(result["schema_version"], device_app.COMMAND_SCHEMA_VERSION)
        registration = self.backend.registration()
        self.assertEqual(registration["base_url"], "http://phone-tailnet.example:8260")
        self.assertEqual([e[0] for e in self.audit.events], ["device_app_registered"])

    def test_register_rejects_bad_payload(self):
        self.assertFalse(self.backend.register({"device_id": "", "base_url": "http://x"})["success"])
        self.assertFalse(self.backend.register({"device_id": "ok1", "base_url": "ftp://x"})["success"])
        self.assertFalse(self.backend.register({"device_id": "bad id!", "base_url": "http://x"})["success"])

    def test_fingerprint_mismatch_rejected(self):
        self.assertFalse(self.backend.register({
            "device_id": "phone-abcd1234",
            "base_url": "http://phone-tailnet.example:8260",
            "token_fingerprint": "sha256:deadbeefdeadbeef",
        })["success"])

    def test_fingerprint_match_accepted(self):
        fingerprint = self.backend._token_fingerprint()
        self.assertTrue(self.backend.register({
            "device_id": "phone-abcd1234",
            "base_url": "http://phone-tailnet.example:8260",
            "token_fingerprint": fingerprint,
        })["success"])

    def test_relay_only_registration_succeeds(self):
        """A device with no direct URL is still registered; transport is separate."""
        result = self.backend.register({"device_id": "phone-relay", "app_version": "0.3.22"})
        self.assertTrue(result["success"])
        self.assertEqual(self.backend.direct_urls(), [])
        self.assertEqual(self.backend.registration()["device_id"], "phone-relay")


class RebindTests(unittest.TestCase):
    """P1-C: a new binding must not inherit the previous device's samples."""

    def setUp(self):
        self.backend = device_app.DeviceAppBackend(FakeConfig(app_shared_token="secret"), RecordingAudit())

    def test_rebind_clears_status_and_bumps_generation(self):
        self.backend.register({"device_id": "phone-a", "base_url": "http://a:8260"})
        first = self.backend.registration_generation()
        self.backend.record_device_status({"battery_percent": 50, "foreground_package": "com.x"})
        self.assertIsNotNone(self.backend.last_status())
        self.backend.register({"device_id": "phone-b", "base_url": "http://b:8260"})
        self.assertIsNone(self.backend.last_status())
        self.assertEqual(self.backend.status_counts_last_hours(1), 0)
        self.assertGreater(self.backend.registration_generation(), first)

    def test_same_device_reregister_keeps_status(self):
        self.backend.register({"device_id": "phone-a", "base_url": "http://a:8260"})
        generation = self.backend.registration_generation()
        self.backend.record_device_status({"battery_percent": 50})
        self.backend.register({"device_id": "phone-a", "base_url": "http://a:8260"})
        self.assertEqual(self.backend.registration_generation(), generation)
        self.assertEqual(self.backend.last_status()["battery_percent"], 50)

    def test_late_sample_from_previous_device_is_ignored(self):
        self.backend.register({"device_id": "phone-a", "base_url": "http://a:8260"})
        self.backend.register({"device_id": "phone-b", "base_url": "http://b:8260"})
        self.backend.record_device_status({"device_id": "phone-a", "battery_percent": 90})
        self.assertIsNone(self.backend.last_status())


class ExecuteTests(unittest.TestCase):
    def setUp(self):
        self.audit = RecordingAudit()
        self.backend = device_app.DeviceAppBackend(
            FakeConfig(app_shared_token="t", app_command_timeout_seconds=30),
            self.audit,
        )

    def _register(self):
        self.backend.register({"device_id": "phone-x", "base_url": "http://phone:8260"})

    def test_direct_success(self):
        self._register()

        def fake_http(url, token, method="GET", payload=None, timeout=15.0):
            if url.endswith("/health"):
                return {"success": True}
            if url.endswith("/command"):
                return {
                    "type": "result",
                    "command_id": payload["command_id"],
                    "success": True,
                    "action": payload["action"],
                    "output": {"model": "Pixel 9"},
                    "finished_at": 1790000000.0,
                }
            raise AssertionError("unexpected url " + url)

        with patch.object(self.backend, "_http_json", side_effect=fake_http):
            result = self.backend.execute("status", {})
        self.assertTrue(result["success"])
        self.assertEqual(result["backend"], "direct")
        self.assertEqual(result["output"]["model"], "Pixel 9")
        self.assertEqual(len(self.backend.recent_results()), 1)

    def test_relay_fallback_when_direct_down(self):
        # No registration: direct fails with not_registered, relay takes over.
        responses = []
        sent_envelope = {}

        def fake_relay(url, token, method="GET", payload=None, timeout=15.0):
            if url.endswith("/task") and method == "POST":
                responses.append("push")
                sent_envelope.update(json.loads(payload["message"]))
                return {"success": True, "task_id": "r1"}
            if url.endswith("/result/r1"):
                return {
                    "success": True,
                    "result": {
                        "success": True,
                        "ai_response": json.dumps({
                            "type": "result",
                            "command_id": sent_envelope["command_id"],
                            "success": True,
                            "action": "ping",
                            "output": {"pong": True},
                            "finished_at": 1790000000.0,
                        }),
                    },
                }
            raise AssertionError("unexpected url " + url)

        with patch.object(self.backend, "_http_json", side_effect=fake_relay), \
                patch.object(device_app.time, "sleep", lambda _: None):
            self.backend._config["relay_base_url"] = "https://relay.example"
            self.backend._config["relay_token"] = "rt"
            result = self.backend.execute("ping", {})
        self.assertTrue(result["success"])
        self.assertEqual(result["backend"], "relay")

    def test_status_cache_roundtrip(self):
        self.backend.record_device_status({
            "battery_percent": 73,
            "charging": False,
            "foreground_package": "tv.danmaku.bili",
            "screen_on_seconds_today": 10800,
            "shizuku_ready": True,
            "app_version": "0.1.0",
        })
        status = self.backend.last_status()
        self.assertEqual(status["battery_percent"], 73)
        self.assertTrue(status["shizuku_ready"])
        self.assertEqual(status["screen_on_seconds_today"], 10800)

    def test_status_cache_ignores_garbage(self):
        self.backend.record_device_status({"battery_percent": "not-a-number"})
        self.assertIsNone(self.backend.last_status()["battery_percent"])
        self.backend.record_device_status(None)
        self.assertIsNotNone(self.backend.last_status())

    def test_status_flags_are_not_based_on_truthiness(self):
        self.backend.record_device_status({"charging": "false", "shizuku_ready": {"ready": True},
                                           "battery_percent": 150, "screen_on_seconds_today": True})
        status = self.backend.last_status()
        self.assertFalse(status["charging"])
        self.assertIsNone(status["shizuku_ready"])
        self.assertIsNone(status["battery_percent"])
        self.assertIsNone(status["screen_on_seconds_today"])

    def test_out_of_order_status_does_not_replace_newer_sample(self):
        now = device_app.time.time()
        self.backend.record_device_status({"battery_percent": 50, "reported_at": now})
        self.backend.record_device_status({"battery_percent": 80, "reported_at": now - 30})
        self.assertEqual(self.backend.last_status()["battery_percent"], 50)

    def test_unbind_invalidates_the_old_binding_and_clears_cached_state(self):
        self._register()
        old = self.backend.binding()
        self.backend.record_device_status({"battery_percent": 40, "reported_at": device_app.time.time()})
        self.backend.unbind()
        self.assertEqual(self.backend.binding(), ("", old[1] + 1))
        self.assertIsNone(self.backend.registration())
        self.assertIsNone(self.backend.last_status())
        self.assertEqual(self.backend.recent_results(), [])
        with patch.object(self.backend, "_http_json") as http:
            result = self.backend._direct_command(self.backend.build_envelope("ping"), 5, expected_binding=old)
        self.assertEqual(result["error_code"], "device_changed")
        http.assert_not_called()

    def test_relay_waits_for_registration_once_any_phone_is_paired(self):
        self.backend._config.update(relay_base_url="https://relay.example", relay_token="test")
        self.backend.token_lookup = lambda device: (False, "")
        self.backend.paired_deployment = lambda: True
        # Nothing is registered: a Relay task would carry no target and could
        # be claimed by any phone, so the command stops here.
        with patch.object(self.backend, "_http_json") as http:
            result = self.backend.execute("ping", {})
        self.assertEqual(result["error_code"], "not_registered")
        http.assert_not_called()
        # A deployment that never paired keeps the legacy untargeted fallback.
        self.backend.paired_deployment = lambda: False
        self.assertTrue(self.backend.relay_enabled())


class FailoverTests(unittest.TestCase):
    def setUp(self):
        self.config = FakeConfig(app_shared_token="test", app_direct_urls="http://lan.example:8260,http://tailnet.example:8260",
                                 relay_base_url="https://relay.example", relay_token="test", app_command_timeout_seconds=20)
        self.backend = device_app.DeviceAppBackend(self.config, RecordingAudit())

    @staticmethod
    def result(envelope, **updates):
        return {"type": "result", "schema_version": 1, "command_id": envelope["command_id"],
                "action": envelope["action"], "success": True, "output": '{"battery_percent":80}', **updates}

    def test_configured_lan_wins_over_old_tailnet_registration_and_survives_restart(self):
        self.backend.register({"device_id": "test", "base_url": "http://tailnet.example:8260"})
        self.assertEqual(self.backend.direct_urls(), ["http://lan.example:8260", "http://tailnet.example:8260"])
        restarted = device_app.DeviceAppBackend(self.config, RecordingAudit())
        self.assertEqual(restarted.direct_urls(), self.backend.direct_urls())

    def test_lan_offline_uses_tailnet_without_posting_to_lan(self):
        calls = []
        def http(url, token, method="GET", payload=None, timeout=15):
            calls.append((url, method))
            if "lan.example" in url:
                return {"success": False, "error": "offline"}
            if url.endswith("/health"):
                return {"success": True}
            return self.result(payload)
        with patch.object(self.backend, "_http_json", side_effect=http):
            result = self.backend.execute("status")
        self.assertTrue(result["success"])
        self.assertEqual(result["output"], {"battery_percent": 80})
        self.assertEqual(calls, [("http://lan.example:8260/health", "GET"),
                                 ("http://tailnet.example:8260/health", "GET"),
                                 ("http://tailnet.example:8260/command", "POST")])

    def test_explicit_denial_does_not_replay_on_another_route(self):
        calls = []
        def http(url, token, method="GET", payload=None, timeout=15):
            calls.append(url)
            return {"success": True} if url.endswith("/health") else self.result(payload, success=False, error_code="denied")
        with patch.object(self.backend, "_http_json", side_effect=http):
            result = self.backend.execute("close_app", {"package": "a.b"})
        self.assertEqual(result["error_code"], "denied")
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["backend"], "direct")

    def test_transport_failure_reuses_command_id_for_tailnet_and_relay(self):
        envelopes = []
        def http(url, token, method="GET", payload=None, timeout=15):
            if url.endswith("/health"):
                return {"success": True}
            if url.endswith("/command"):
                envelopes.append(payload)
                return {"success": False, "error": "connection dropped"}
            if url.endswith("/task"):
                envelopes.append(json.loads(payload["message"]))
                return {"success": True, "task_id": "test"}
            return {"success": True, "result": {"ai_response": json.dumps(self.result(envelopes[-1]))}}
        with patch.object(self.backend, "_http_json", side_effect=http):
            result = self.backend.execute("status")
        self.assertTrue(result["success"])
        self.assertEqual(result["backend"], "relay")
        self.assertEqual(len(envelopes), 3)
        self.assertEqual(len({item["command_id"] for item in envelopes}), 1)

    def test_mismatched_result_is_rejected_and_not_replayed(self):
        for update in ({"command_id": "another"}, {"action": "home"}, {"type": "other"}, {"schema_version": 2}):
            # Start each round without a cached success URL: a cached one skips
            # the health probe by design, which would make this count 1.
            self.backend._active_url = ""

            def http(url, token, method="GET", payload=None, timeout=15):
                return {"success": True} if url.endswith("/health") else self.result(payload, **update)
            with patch.object(self.backend, "_http_json", side_effect=http) as call:
                result = self.backend.execute("status")
            self.assertEqual(result["error_code"], "invalid_result")
            self.assertEqual(call.call_count, 2)

    def test_direct_and_relay_share_one_timeout_budget(self):
        clock = [0.0]
        def http(url, token, method="GET", payload=None, timeout=15):
            self.assertLessEqual(timeout, 20 - clock[0])
            clock[0] += timeout
            return {"success": False, "error": "timeout"}
        with patch.object(device_app.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(self.backend, "_http_json", side_effect=http):
            self.backend.execute("ping")
        self.assertLessEqual(clock[0], 20)

    def test_timeline_atomic_restart_and_reminder_event_deduplication(self):
        with tempfile.TemporaryDirectory() as directory:
            self.config["app_state_path"] = str(Path(directory) / "state.json")
            backend = device_app.DeviceAppBackend(self.config, RecordingAudit())
            first = backend.timeline_append("reminder", "提醒", "喝水", event="reminder_due", notify=True,
                                            reminder_id="r1", notification_id="reminder-r1")
            restarted = device_app.DeviceAppBackend(self.config, RecordingAudit())
            same = restarted.timeline_append("reminder", "提醒", "喝水", event="reminder_due", notify=True,
                                             reminder_id="r1", notification_id="reminder-r1")
            self.assertEqual(first, same)
            self.assertEqual(len(restarted.timeline_since(0)), 1)
            with patch.object(device_app.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    restarted.timeline_append("reminder", "bad", "bad")
            self.assertEqual(restarted.timeline_since(0), [first])
            self.assertEqual(json.loads(Path(self.config["app_state_path"]).read_text(encoding="utf-8"))["timeline"], [first])


class AttemptWindowTests(unittest.TestCase):
    """Issue #1: inherently slow reads need more than the flat 8 s attempt cap."""

    def setUp(self):
        self.backend = device_app.DeviceAppBackend(
            FakeConfig(app_shared_token="t", app_direct_urls="http://phone:8260",
                       app_command_timeout_seconds=200),
            RecordingAudit())
        self.backend.register({"device_id": "phone-x", "base_url": "http://phone:8260"})

    @staticmethod
    def result(payload):
        return {"type": "result", "schema_version": 1, "command_id": payload["command_id"],
                "action": payload["action"], "success": True, "output": "ok",
                "finished_at": 1790000000.0}

    def test_slow_action_gets_a_long_attempt_window(self):
        timeouts = []

        def http(url, token, method="GET", payload=None, timeout=15.0):
            timeouts.append(timeout)
            if url.endswith("/health"):
                return {"success": True}
            return self.result(payload)

        with patch.object(self.backend, "_http_json", side_effect=http):
            result = self.backend.execute("screen_text")
        self.assertTrue(result["success"])
        # The app bounds screen_text to ~29 s worst case (8 s dump leash +
        # cat + dumpsys fallback); the window must cover that.
        self.assertGreaterEqual(timeouts[-1], 30.0)

    def test_fast_actions_keep_the_short_cap(self):
        timeouts = []

        def http(url, token, method="GET", payload=None, timeout=15.0):
            timeouts.append(timeout)
            if url.endswith("/health"):
                return {"success": True}
            return self.result(payload)

        with patch.object(self.backend, "_http_json", side_effect=http):
            self.backend.execute("ping")
        self.assertLessEqual(timeouts[-1], 8.0)

    def test_attempt_window_never_exceeds_the_caller_budget(self):
        timeouts = []

        def http(url, token, method="GET", payload=None, timeout=15.0):
            timeouts.append(timeout)
            if url.endswith("/health"):
                return {"success": True}
            return self.result(payload)

        with patch.object(self.backend, "_http_json", side_effect=http):
            self.backend.execute("screen_text", timeout=10.0)
        self.assertLessEqual(timeouts[-1], 10.0)

    def test_shorter_budget_is_sent_to_the_device(self):
        with patch.object(self.backend, "_direct_command", return_value={"success": True}) as direct:
            self.backend.execute("ping", timeout=5)
        self.assertEqual(direct.call_args.args[0]["deadline"], 5)

    def test_invalid_budgets_never_send_a_command(self):
        with patch.object(self.backend, "_direct_command") as direct:
            for value in (0, -1, float("nan"), float("inf"), "invalid"):
                self.assertEqual(self.backend.execute("ping", timeout=value)["error_code"], "bad_args")
        direct.assert_not_called()

    def test_relay_expiry_returns_immediately(self):
        self.backend._config.update(relay_base_url="https://relay.example", relay_token="test")
        with patch.object(self.backend, "_http_json", side_effect=[
            {"success": True, "task_id": "r1"},
            {"success": True, "result": {"status": "expired"}},
        ]) as http:
            result = self.backend._relay_submit(self.backend.build_envelope("ping"), 10)
        self.assertEqual(result["error_code"], "relay_expired")
        self.assertEqual(http.call_count, 2)

    def test_invalid_relay_task_id_is_rejected(self):
        self.backend._config.update(relay_base_url="https://relay.example", relay_token="test")
        with patch.object(self.backend, "_http_json", return_value={"success": True, "task_id": "../other"}) as http:
            result = self.backend._relay_submit(self.backend.build_envelope("ping"), 10)
        self.assertEqual(result["error_code"], "invalid_result")
        self.assertEqual(http.call_count, 1)


class HttpJsonErrorCodeTests(unittest.TestCase):
    """Transport failures must carry a code: stalled read vs broken link (issue #1)."""

    def setUp(self):
        self.backend = device_app.DeviceAppBackend(FakeConfig(app_shared_token="t"), RecordingAudit())

    def test_read_timeout_reports_timeout_code(self):
        with patch.object(device_app, "open_http", side_effect=TimeoutError("The read operation timed out")):
            result = self.backend._http_json("http://phone:8260/health", "t")
        self.assertEqual(result["error_code"], "timeout")
        self.assertIn("timed out", result["error"])

    def test_urlerror_wrapping_a_timeout_reports_timeout_code(self):
        with patch.object(device_app, "open_http",
                   side_effect=device_app.urllib.error.URLError(TimeoutError("timed out"))):
            result = self.backend._http_json("http://phone:8260/health", "t")
        self.assertEqual(result["error_code"], "timeout")

    def test_refused_connection_reports_connection_failed_code(self):
        with patch.object(device_app, "open_http", side_effect=ConnectionRefusedError("refused")):
            result = self.backend._http_json("http://phone:8260/health", "t")
        self.assertEqual(result["error_code"], "connection_failed")


if __name__ == "__main__":
    unittest.main()
