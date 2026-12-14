"""Real Quart requests with only the AstrBot host interfaces stubbed."""
import asyncio
import importlib.util
import json
import logging
import sys
import tempfile
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

from quart import Quart

ROOT = Path(__file__).parents[1]
api = types.ModuleType("astrbot.api")
api.AstrBotConfig = dict
api.logger = logging.getLogger(__name__)
event_api = types.ModuleType("astrbot.api.event")
event_api.AstrMessageEvent = object


class _NoOpFilter:
    class EventMessageType:
        PRIVATE_MESSAGE = "private"
        GROUP_MESSAGE = "group"

    def __getattr__(self, name):
        return lambda *args, **kwargs: (lambda function: function)


event_api.filter = _NoOpFilter()


class Chain:
    def message(self, text):
        self.text = text
        return self


event_api.MessageChain = Chain
star_api = types.ModuleType("astrbot.api.star")


class Star:
    def __init__(self, context):
        self.context = context


star_api.Star = Star
package = types.ModuleType("phone_agent_api_test")
package.__path__ = [str(ROOT)]
spec = importlib.util.spec_from_file_location("phone_agent_api_test.main", ROOT / "main.py")
module = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"astrbot": types.ModuleType("astrbot"), "astrbot.api": api,
                             "astrbot.api.event": event_api, "astrbot.api.star": star_api,
                             "phone_agent_api_test": package}):
    spec.loader.exec_module(module)


class AppApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config = {"enabled": True, "control_backend": "app", "enable_reminder_tools": True,
                       "enable_audit_tool": True, "enable_observe_tool": True}
        for key in ("reminders_path", "app_state_path", "audit_log_path", "tasks_path", "policy_state_path",
                    "notification_path", "task_runs_path", "health_connect_path"):
            self.config[key] = str(Path(self.temp.name) / (key + ".json"))
        self.plugins = []
        self.create_plugin()

    def create_plugin(self):
        self.app = Quart(__name__ + str(len(self.plugins)))
        context = types.SimpleNamespace(send_message=AsyncMock())
        def register(path, handler, methods, description):
            self.app.add_url_rule(path, str(len(self.app.view_functions)), handler, methods=methods)
        context.register_web_api = register
        self.plugin = module.PhoneAgentPlugin(context, self.config)
        self.plugins.append(self.plugin)
        self.client = self.app.test_client()

    async def asyncTearDown(self):
        for plugin in self.plugins:
            await plugin.terminate()
        self.temp.cleanup()

    async def post(self, suffix, payload, **kwargs):
        return await self.client.post("/astrbot_plugin_phone_agent" + suffix, json=payload, **kwargs)

    async def add(self, text="喝水", minutes=1, request_id=None):
        payload = {"text": text, "minutes": minutes, "request_id": request_id or str(uuid.uuid4())}
        response = await self.post("/app/reminders", payload)
        self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
        return payload, (await response.get_json())["reminder"]

    async def fire(self, reminder_id, offset=-1):
        task = self.plugin._reminder_tasks.pop(reminder_id)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.plugin._reminders[reminder_id]["due"] = time.time() + offset
        await asyncio.wait_for(self.plugin._run_reminder(reminder_id), 1)

    async def test_state_does_not_probe_offline_phone(self):
        with patch.object(self.plugin.device_app, "health", side_effect=AssertionError("must not probe")):
            response = await asyncio.wait_for(self.client.get("/astrbot_plugin_phone_agent/app/state"), 1)
        data = await response.get_json()
        self.assertEqual(data["api_version"], 3)
        self.assertEqual(data["features"], {
            "reminders": True, "audit": True,
            "policy": False, "observe": True, "screenshot": False, "notifications": False,
        })
        self.assertEqual(data["reminders"], [])

    async def test_dashboard_discards_health_if_disabled_during_read(self):
        self.config["enable_health_tools"] = True
        def read_and_disable(days):
            self.config["enable_health_tools"] = False
            return {"source": "health_connect", "available": True, "fresh": True,
                    "days": [{"date": "2026-11-11", "steps": 123}]}
        with patch.object(self.plugin.device_app, "health", return_value={"available": False}), \
             patch.object(self.plugin, "_read_health_db_sync", side_effect=read_and_disable):
            response = await self.client.get("/astrbot_plugin_phone_agent/status")
        health = (await response.get_json())["health"]
        self.assertFalse(health["available"])
        self.assertIsNone(health["latest"])
        self.assertEqual(health["error"], "health_tools_disabled")

    async def test_dashboard_status_does_not_read_health_when_switches_are_disabled(self):
        self.config["enable_health_tools"] = True
        sample = {"source": "health_connect", "available": True, "fresh": True,
                  "days": [{"date": "2026-11-11", "steps": 123}]}
        with patch.object(self.plugin.device_app, "health", return_value={"available": False}), \
                patch.object(self.plugin, "_read_health_db_sync", return_value=sample) as read:
            first = await self.client.get("/astrbot_plugin_phone_agent/status")
            self.assertEqual((await first.get_json())["health"]["latest"]["steps"], 123)
            self.assertEqual(read.call_count, 1)
            for enabled, feature, error in [(True, False, "health_tools_disabled"),
                                            (False, True, "phone_agent_disabled")]:
                with self.subTest(enabled=enabled, feature=feature):
                    self.config["enabled"] = enabled
                    self.config["enable_health_tools"] = feature
                    response = await self.client.get("/astrbot_plugin_phone_agent/status")
                    self.assertEqual(response.status_code, 200)
                    data = await response.get_json()
                    self.assertFalse(data["health"]["available"])
                    self.assertFalse(data["health"]["fresh"])
                    self.assertIsNone(data["health"]["source"])
                    self.assertIsNone(data["health"]["latest"])
                    self.assertEqual(data["health"]["days"], 0)
                    self.assertEqual(data["health"]["origin_packages"], [])
                    self.assertEqual(data["health"]["error"], error)
                    self.assertEqual(read.call_count, 1)

    async def test_app_state_exposes_night_guard_and_device_status(self):
        """G2: /app/state must include night_guard, device_last_status, and sleep_mode."""
        self.plugin.device_app.record_device_status(
            {"foreground_package": "tv.danmaku.bili", "battery_percent": 42,
             "shizuku_ready": True, "screen_interactive": True, "reported_at": time.time()})
        response = await asyncio.wait_for(self.client.get("/astrbot_plugin_phone_agent/app/state"), 1)
        data = await response.get_json()
        self.assertIn("night_guard", data)
        self.assertIn("device_last_status", data)
        self.assertIn("sleep_mode", data)
        self.assertEqual(data["device_last_status"]["battery_percent"], 42)
        self.assertEqual(data["device_last_status"]["foreground_package"], "tv.danmaku.bili")
        self.assertTrue(data["night_guard"]["dry_run"])

    async def test_create_cancel_and_idempotency_survive_restart(self):
        payload, reminder = await self.add(text="喝水\n休息一下")
        retry = await self.post("/app/reminders", payload)
        self.assertEqual((await retry.get_json())["reminder"], reminder)
        conflict = await self.post("/app/reminders", {**payload, "text": "different"})
        self.assertEqual(conflict.status_code, 409)
        cancelled = await self.post("/app/reminders/cancel", {"reminder_id": reminder["id"]})
        self.assertEqual((await cancelled.get_json())["status"], "cancelled")
        await self.plugin.terminate()
        self.create_plugin()
        retry = await self.post("/app/reminders", payload)
        self.assertEqual((await retry.get_json())["reminder"]["status"], "cancelled")
        self.assertEqual(self.plugin._reminders, {})
        self.assertFalse(any(item["notify"] for item in self.plugin.device_app.timeline_since(0, 100)))

    async def test_due_app_reminder_only_publishes_one_durable_phone_event(self):
        payload, reminder = await self.add()
        # The plugin has no direct phone-push path any more: a due reminder is
        # published as a timeline event only.
        await self.fire(reminder["id"])
        self.plugin.context.send_message.assert_not_called()
        self.assertEqual(self.plugin._reminders, {})
        events = self.plugin.device_app.timeline_since(0, 100)
        due = [item for item in events if item["event"] == "reminder_due"]
        self.assertEqual(len(due), 1)
        self.assertTrue(due[0]["notify"])
        self.assertEqual(due[0]["notification_id"], "reminder-" + reminder["id"])
        await self.plugin.terminate()
        self.create_plugin()
        self.assertEqual(self.plugin.device_app.timeline_since(0, 100), events)
        retry = await self.post("/app/reminders", payload)
        self.assertEqual((await retry.get_json())["reminder"]["status"], "fired")

    async def test_crash_after_due_timeline_before_pending_delete_does_not_duplicate(self):
        _, reminder = await self.add()
        reminder_id = reminder["id"]
        await self.plugin.terminate()
        self.plugin._reminders[reminder_id]["due"] = time.time() - 1
        self.plugin._save_reminders()
        original = self.plugin.device_app.timeline_append(
            "reminder", "提醒", reminder["text"], event="reminder_due", notify=True,
            reminder_id=reminder_id, notification_id="reminder-" + reminder_id)
        self.create_plugin()
        await asyncio.gather(*list(self.plugin._reminder_tasks.values()))
        due = [item for item in self.plugin.device_app.timeline_since(0, 100) if item["event"] == "reminder_due"]
        self.assertEqual(due, [original])
        self.assertEqual(self.plugin._reminders, {})

    async def test_restart_recovers_overdue_and_expires_older_than_one_day(self):
        _, recent = await self.add()
        _, stale = await self.add()
        await self.plugin.terminate()
        self.plugin._reminders[recent["id"]]["due"] = time.time() - 10
        self.plugin._reminders[stale["id"]]["due"] = time.time() - 86401
        self.plugin._save_reminders()
        self.create_plugin()
        await asyncio.gather(*list(self.plugin._reminder_tasks.values()))
        events = self.plugin.device_app.timeline_since(0, 100)
        self.assertEqual(sum(item["notify"] for item in events), 1)
        self.assertTrue(any(item["event"] == "reminder_expired" for item in events))
        self.plugin.context.send_message.assert_not_called()
        self.assertEqual(self.plugin._reminders, {})

    async def test_legacy_chat_reminder_still_sends_originating_session(self):
        self.plugin._reminders["legacy"] = {"text": "休息", "session": "test:chat:1", "due": time.time() - 1}
        self.plugin._save_reminders()
        await self.plugin._run_reminder("legacy")
        self.plugin.context.send_message.assert_awaited_once()
        self.assertEqual(self.plugin.context.send_message.call_args.args[0], "test:chat:1")

    async def test_storage_failure_never_claims_success_or_drops_pending(self):
        payload = {"text": "喝水", "minutes": 1, "request_id": str(uuid.uuid4())}
        with patch.object(self.plugin, "_save_reminders", side_effect=OSError("disk full")):
            response = await self.post("/app/reminders", payload)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.plugin._reminders, {})
        _, reminder = await self.add()
        with patch.object(self.plugin, "_save_reminders", side_effect=OSError("disk full")):
            response = await self.post("/app/reminders/cancel", {"reminder_id": reminder["id"]})
        self.assertEqual(response.status_code, 503)
        self.assertIn(reminder["id"], self.plugin._reminders)

    async def test_invalid_json_nan_boolean_and_fractional_minutes(self):
        url = "/astrbot_plugin_phone_agent/app/reminders"
        for data in ('{', 'null', '[]', '{"minutes":NaN}', '{"minutes":Infinity}'):
            response = await self.client.post(url, data=data, headers={"Content-Type": "application/json"})
            self.assertEqual(response.status_code, 400)
        for minutes in (True, 1.5, "1", 0, 10081):
            response = await self.post("/app/reminders", {"text": "x", "minutes": minutes, "request_id": str(uuid.uuid4())})
            self.assertEqual(response.status_code, 400)
        response = await self.post("/app/reminders/cancel", {})
        self.assertEqual(response.status_code, 400)

    async def test_disabled_features_and_cross_origin_write_denied(self):
        payload = {"text": "x", "minutes": 1, "request_id": str(uuid.uuid4())}
        response = await self.post("/app/reminders", payload, headers={"Origin": "https://other.example"})
        self.assertEqual(response.status_code, 403)
        self.config["enable_reminder_tools"] = False
        self.assertEqual((await self.post("/app/reminders", payload)).status_code, 403)
        self.config["enabled"] = False
        self.assertEqual((await self.client.get("/astrbot_plugin_phone_agent/app/state")).status_code, 503)

    async def test_app_action_never_uses_adb_and_enforces_personal_scope(self):
        with patch.object(self.plugin, "_authorized", return_value=True), \
                patch.object(self.plugin.device_app, "execute", return_value={"success": True}) as app_call, \
                patch.object(self.plugin, "_ensure_device", side_effect=AssertionError("no ADB")):
            # Sensing action on Personal executes via device_app, never ADB.
            result = json.loads(await self.plugin.phone_action(object(), action="status"))
            self.assertTrue(result["success"])
            app_call.assert_called_once()
            # Remote-control / UI actions are rejected on the Personal phone.
            for action in ("open_app", "tap"):
                result = json.loads(await self.plugin.phone_action(object(), action=action, package="a.b", x=10, y=20))
                self.assertFalse(result["success"])
                self.assertEqual(result["error_code"], "personal_action_not_allowed")
            # Removed legacy workflow action is rejected as unsupported.
            result = json.loads(await self.plugin.phone_action(object(), action="trigger_workflow"))
            self.assertFalse(result["success"])

    async def test_notification_forwarding_dedupes_and_persists(self):
        self.config["enable_notification_tool"] = True
        self.create_plugin()
        batch = {"notifications": [
            {"key": "k1", "package": "com.tencent.mm", "title": "张三", "text": "在吗", "posted_at": 1000.0},
            {"key": "k2", "package": "com.android.dialer", "title": "未接来电", "text": "138****0000", "posted_at": 1001.0},
        ]}
        response = await self.post("/app/notifications", batch)
        self.assertEqual(response.status_code, 200)
        body = await response.get_json()
        self.assertEqual(body["added"], 2)
        # Replaying the same keys must not duplicate entries.
        body = await (await self.post("/app/notifications", batch)).get_json()
        self.assertEqual(body["added"], 0)
        self.assertEqual(body["total"], 2)
        listed = await (await self.client.get("/astrbot_plugin_phone_agent/app/notifications")).get_json()
        self.assertEqual(len(listed["notifications"]), 2)
        # A fresh instance loads the store from disk.
        self.create_plugin()
        reloaded = await (await self.client.get("/astrbot_plugin_phone_agent/app/notifications")).get_json()
        self.assertEqual(len(reloaded["notifications"]), 2)

    async def test_notification_route_respects_feature_flag_and_payload_shape(self):
        # Feature off: writes are refused, and the route is not even registered.
        self.config["enable_notification_tool"] = False
        self.create_plugin()
        response = await self.post("/app/notifications", {"notifications": []})
        self.assertEqual(response.status_code, 404)
        self.config["enable_notification_tool"] = True
        self.create_plugin()
        self.assertEqual((await self.post("/app/notifications", {"notifications": "nope"})).status_code, 400)
        self.assertEqual((await self.post("/app/notifications", {"notifications": [{"key": "x", "title": float("nan")}]})).status_code, 400)

    async def test_phone_notifications_tool_filters_by_package(self):
        self.config["enable_notification_tool"] = True
        self.create_plugin()
        await self.post("/app/notifications", {"notifications": [
            {"key": "k1", "package": "com.tencent.mm", "title": "张三", "text": "在吗", "posted_at": 1000.0},
            {"key": "k2", "package": "com.android.dialer", "title": "未接来电", "text": "电话", "posted_at": 1001.0},
        ]})
        with patch.object(self.plugin, "_authorized", return_value=True):
            result = json.loads(await self.plugin.phone_notifications(object()))
            self.assertTrue(result["success"])
            self.assertEqual(result["count"], 2)
            filtered = json.loads(await self.plugin.phone_notifications(object(), package="com.tencent.mm"))
            self.assertEqual(filtered["count"], 1)
            self.assertEqual(filtered["notifications"][0]["title"], "张三")

    async def test_failed_notification_save_is_retryable_and_survives_restart(self):
        self.config["enable_notification_tool"] = True
        self.create_plugin()
        batch = {"notifications": [{"key": "retry-key", "title": "test", "posted_at": 1000}]}
        with patch.object(self.plugin, "_save_notifications", side_effect=OSError("disk full")):
            response = await self.post("/app/notifications", batch)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.plugin._notifications, [])
        response = await self.post("/app/notifications", batch)
        self.assertEqual((await response.get_json())["added"], 1)
        self.create_plugin()
        self.assertEqual(self.plugin._notifications[0]["key"], "retry-key")

    async def test_oversized_notification_timestamp_does_not_partially_mutate_batch(self):
        self.config["enable_notification_tool"] = True
        self.create_plugin()
        batch = {"notifications": [
            {"key": "valid", "title": "test", "posted_at": 1000},
            {"key": "huge-time", "title": "test", "posted_at": 10 ** 400},
        ]}
        response = await self.post("/app/notifications", batch)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await response.get_json())["added"], 2)
        self.create_plugin()
        self.assertEqual(len(self.plugin._notifications), 2)
        self.assertLess(self.plugin._notifications[0]["posted_at"], time.time() + 1)

    async def test_device_command_enforces_switch_backend_and_feature_flags(self):
        with patch.object(self.plugin.device_app, "execute") as execute:
            self.config["enabled"] = False
            self.assertEqual((await self.post("/device/command", {"action": "status"})).status_code, 503)
            self.config["enabled"] = True
            self.config["control_backend"] = "adb"
            self.assertEqual((await self.post("/device/command", {"action": "status"})).status_code, 409)
            self.config["control_backend"] = "app"
            for action in ("screenshot", "location", "usage_stats", "suspend_app", "suspend_video_apps", "home"):
                self.assertEqual((await self.post("/device/command", {"action": action})).status_code, 403)
            execute.assert_not_called()

    async def test_device_command_rejects_non_object_args_and_non_finite_numbers(self):
        with patch.object(self.plugin.device_app, "execute") as execute:
            for args in ([], "value", None, {"x": float("inf")}, {"x": float("nan")}):
                response = await self.post("/device/command", {"action": "tap", "args": args})
                self.assertEqual(response.status_code, 400)
            execute.assert_not_called()

    async def test_device_command_cannot_suspend_protected_packages(self):
        self.config["enable_policy_tools"] = True
        with patch.object(self.plugin.device_app, "execute") as execute:
            response = await self.post("/device/command", {"action": "suspend_app", "args": {"package": "com.android.systemui"}})
            self.assertEqual(response.status_code, 403)
            execute.assert_not_called()

    async def test_config_rejects_non_finite_integer_without_mutating_config(self):
        before = dict(self.config)
        response = await self.post("/config", {"operit_timeout_seconds": float("inf")})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.config, before)

    async def test_screen_text_cannot_bypass_feature_or_group_privacy(self):
        event = types.SimpleNamespace(unified_msg_origin="qq:GroupMessage:group")
        with patch.object(self.plugin, "_authorized", return_value=True), \
                patch.object(self.plugin.device_app, "execute") as execute:
            result = json.loads(await self.plugin.phone_action(event, action="screen_text"))
            self.assertFalse(result["success"])
            self.config["enable_observe_tool"] = False
            event.unified_msg_origin = "qq:FriendMessage:user"
            result = json.loads(await self.plugin.phone_action(event, action="screen_text"))
            self.assertFalse(result["success"])
            execute.assert_not_called()

    async def test_private_approval_works_without_night_guard(self):
        self.config.update({"enable_night_guard": False, "enable_task_execute": True, "allowed_user_ids": "user"})
        event = types.SimpleNamespace(
            unified_msg_origin="qq_official:PrivateMessage:user", get_sender_id=lambda: "user",
            get_messages=lambda: [types.SimpleNamespace(text="可以")], send=AsyncMock(),
        )
        with patch.object(self.plugin, "_chat_task_decision", new=AsyncMock(return_value="已执行")) as decide:
            await self.plugin.on_private_message(event)
            decide.assert_awaited_once_with("user", "可以")
            event.send.assert_awaited_once()
            self.assertEqual(self.plugin._night_guard_states, {})
            decide.reset_mock()
            event.unified_msg_origin = "qq:GroupMessage:group"
            await self.plugin.on_private_message(event)
            decide.assert_not_awaited()

    async def test_cancelled_adb_call_kills_and_reaps_process(self):
        entered = asyncio.Event()
        calls = 0

        async def communicate():
            nonlocal calls
            calls += 1
            if calls == 1:
                entered.set()
                await asyncio.Event().wait()
            return b"", b""

        process = types.SimpleNamespace(returncode=None, communicate=AsyncMock(side_effect=communicate))
        from unittest.mock import Mock
        process.kill = Mock()
        with patch.object(module.asyncio, "create_subprocess_exec", new=AsyncMock(return_value=process)):
            running = asyncio.create_task(self.plugin._run("devices"))
            await asyncio.wait_for(entered.wait(), 1)
            running.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await running
        process.kill.assert_called_once()
        self.assertEqual(calls, 2)

    async def test_registered_optional_routes_recheck_feature_switch(self):
        self.config["enable_notification_tool"] = True
        self.create_plugin()
        self.config["enable_notification_tool"] = False
        response = await self.client.get("/astrbot_plugin_phone_agent/app/notifications")
        self.assertEqual(response.status_code, 403)

    async def test_phone_screenshot_decodes_image_and_survives_missing_delivery(self):
        import base64 as _b64
        self.config["enable_screenshot_tool"] = True
        self.create_plugin()
        bot = await self._register_bot()
        raw = b"\xff\xd8\xff\xe0fake-jpeg-bytes"
        payload = {"success": True, "output": {"format": "jpeg", "width": 8, "height": 6,
                                              "bytes": len(raw), "data_base64": _b64.b64encode(raw).decode()}}
        with patch.object(self.plugin, "_authorized", return_value=True), \
                patch.object(bot, "execute", return_value=payload) as call:
            result = json.loads(await self.plugin.phone_screenshot(object(), caption="看看屏幕"))
            self.assertTrue(result["success"])
            self.assertEqual(result["bytes"], len(raw))
            self.assertEqual(result["width"], 8)
            self.assertEqual(call.call_args.args[0], "screenshot")
            # The test harness has no Image component, so delivery reports false
            # rather than claiming the picture arrived.
            self.assertFalse(result["delivered"])
            self.assertIn("note", result)

    async def test_phone_screenshot_rejects_bad_or_oversized_data(self):
        import base64 as _b64
        self.config["enable_screenshot_tool"] = True
        self.create_plugin()
        bot = await self._register_bot()
        with patch.object(self.plugin, "_authorized", return_value=True), \
                patch.object(bot, "execute",
                             return_value={"success": True, "output": {"data_base64": "!!!not-base64!!!"}}):
            result = json.loads(await self.plugin.phone_screenshot(object()))
            self.assertFalse(result["success"])
        oversized = _b64.b64encode(b"x" * (2200001)).decode()
        with patch.object(self.plugin, "_authorized", return_value=True), \
                patch.object(bot, "execute",
                             return_value={"success": True, "output": {"data_base64": oversized}}):
            result = json.loads(await self.plugin.phone_screenshot(object()))
            self.assertFalse(result["success"])
            self.assertIn("too large", result["error"])
        with patch.object(self.plugin, "_authorized", return_value=True), \
                patch.object(bot, "execute",
                             return_value={"success": False, "error": "no shizuku"}):
            result = json.loads(await self.plugin.phone_screenshot(object()))
            self.assertFalse(result["success"])
            self.assertEqual(result["error"], "no shizuku")

    async def test_backend_alias_save_and_selected_connection_test(self):
        response = await self.post("/config", {"control_backend": "phone_buddy", "app_direct_urls": "http://phone.example:8260"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.config["control_backend"], "app")
        with patch.object(self.plugin.device_app, "health", return_value={"available": True}):
            response = await self.post("/test_backend", {})
            self.assertTrue((await response.get_json())["success"])

    # -- P1-E stage 3 routes

    async def test_grant_requires_a_registered_device(self):
        self.plugin.config["enable_task_execute"] = True
        response = await self.post("/app/grant", {"actions": ["home"], "ttl_seconds": 60})
        self.assertEqual(response.status_code, 409)
        self.assertEqual((await response.get_json())["error_code"], "no_device")

    async def test_grant_rejects_non_write_actions(self):
        self.plugin.config["enable_task_execute"] = True
        self.plugin.device_app.registration = lambda: {"device_id": "dev-1"}
        response = await self.post("/app/grant", {"actions": ["observe"], "ttl_seconds": 60})
        self.assertEqual(response.status_code, 400)
        self.assertEqual((await response.get_json())["error_code"], "invalid_actions")

    async def test_grant_issues_a_scoped_grant(self):
        self.plugin.config["enable_task_execute"] = True
        self.plugin.device_app.registration = lambda: {"device_id": "dev-1"}
        response = await self.post("/app/grant",
                                   {"actions": ["home"], "ttl_seconds": 120, "max_steps": 2})
        self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
        grant = (await response.get_json())["grant"]
        self.assertTrue(grant["grant_id"])
        self.assertEqual(grant["max_steps"], 2)

    async def test_task_run_is_disabled_by_default(self):
        self.plugin.device_app.registration = lambda: {"device_id": "dev-1"}
        response = await self.post("/app/task/run", {"goal": "回到桌面", "grant_id": "x"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual((await response.get_json())["error_code"], "disabled")

    async def test_task_run_requires_a_grant(self):
        self.plugin.device_app.registration = lambda: {"device_id": "dev-1"}
        self.plugin.config["enable_task_execute"] = True
        response = await self.post("/app/task/run", {"goal": "回到桌面"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual((await response.get_json())["error_code"], "grant_required")
    # -- P1-E stage 4 routes

    async def _register(self):
        """Register the Personal phone through the real route so it has a role."""
        response = await self.post("/device/register", {"device_id": "dev-1", "device_kind": "personal",
            "base_url": "http://dev-1:8260", "app_version": "0.6.0"})
        self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
        self.plugin.config["enable_task_execute"] = True

    async def _register_bot(self, device_id="bot-1", version="0.6.0"):
        """Register one Bot phone through the real route and return its backend."""
        response = await self.post("/device/register", {"device_id": device_id, "device_kind": "bot",
            "base_url": "http://" + device_id + ":8260", "app_version": version})
        self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
        return self.plugin._devices.backend(device_id)

    def audit_operations(self):
        path = Path(self.config["audit_log_path"])
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    async def test_repeated_registration_and_unchanged_heartbeats_are_audited_once(self):
        # The App re-registers every minute and heartbeats every 45 seconds.
        # Logging each one buried the real audit and grew the file without bound.
        payload = {"device_id": "dev-1", "device_kind": "personal",
                   "base_url": "http://dev-1:8260", "app_version": "0.6.0"}
        await self.post("/device/register", payload)
        await self.post("/device/register", payload)
        heartbeat = {"device_id": "dev-1", "foreground_package": "com.example.video", "screen_interactive": True}
        for _ in range(3):
            response = await self.post("/device/status", heartbeat)
            self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
        self.assertEqual([record["operation"] for record in self.audit_operations()],
                         ["device_app_registered", "device_register", "device_status_received"])
        # A changed address and a changed foreground app are real events.
        await self.post("/device/register", {**payload, "base_url": "http://dev-1:8261"})
        await self.post("/device/status", {**heartbeat, "foreground_package": "com.example.other"})
        self.assertEqual([record["operation"] for record in self.audit_operations()][3:],
                         ["device_app_registered", "device_register", "device_status_received"])
        # A refused registration is always logged.
        await self.post("/device/register", {"device_id": "bad id", "device_kind": "personal"})
        self.assertEqual(self.audit_operations()[-1]["operation"], "device_register")
        self.assertFalse(self.audit_operations()[-1]["success"])

    async def test_audit_log_rolls_over_and_keeps_one_previous_file(self):
        with patch.object(module, "AUDIT_MAX_BYTES", 400):
            for index in range(41):
                self.plugin._audit("synthetic", index=index, text="x" * 40)
        path = Path(self.config["audit_log_path"])
        rolled = path.with_name(path.name + ".1")

        def indexes(file):
            return [json.loads(line)["index"] for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]

        live, previous = indexes(path), indexes(rolled)
        self.assertEqual(live[-1], 40)
        self.assertTrue(previous and max(previous) < min(live))
        self.assertLessEqual(rolled.stat().st_size, 500)

    async def test_propose_waits_for_a_human(self):
        await self._register()
        self.config["task_execute_allowed_actions"] = "suspend_app,unsuspend_app"
        self.config["app_aliases_json"] = json.dumps({"抖音": "com.ss.android.ugc.aweme"})
        response = await self.post("/app/task/propose", {"goal": "暂停抖音"})
        self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
        body = await response.get_json()
        self.assertEqual(body["run"]["status"], "waiting_approval")
        self.assertEqual(body["approval"]["actions"], ["suspend_app"])
        self.assertGreater(body["approval"]["expires_at"], time.time())

    async def test_propose_without_device_is_rejected(self):
        self.plugin.config["enable_task_execute"] = True
        response = await self.post("/app/task/propose", {"goal": "回到桌面"})
        self.assertEqual(response.status_code, 409)

    async def test_reject_cancels_the_run(self):
        await self._register()
        proposed = await (await self.post("/app/task/propose", {"goal": "暂停抖音"})).get_json()
        approval_id = proposed["approval"]["approval_id"]
        response = await self.post("/app/task/reject", {"approval_id": approval_id, "reason": "不要"})
        self.assertEqual(response.status_code, 200)
        body = await response.get_json()
        self.assertEqual(body["approval"]["status"], "rejected")
        run = self.plugin._task_runs.run(proposed["run"]["run_id"])
        self.assertEqual(run.status, "cancelled")

    async def test_approve_issues_a_grant_and_runs_once(self):
        # The proposal belongs to a user on the allowlist; an empty allowlist
        # authorizes nobody, so it could never be approved.
        await self._register()
        self.config.update(allowed_user_ids="owner",
                           task_execute_allowed_actions="suspend_app,unsuspend_app",
                           app_aliases_json=json.dumps({"抖音": "com.ss.android.ugc.aweme"}))
        proposed = await (await self.post("/app/task/propose", {"goal": "暂停抖音"})).get_json()
        approval_id = proposed["approval"]["approval_id"]
        with patch.object(self.plugin._task_executor, "execute", new=AsyncMock(side_effect=lambda run, **kw: run)) as execute:
            response = await self.post("/app/task/approve", {"approval_id": approval_id})
            self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
            self.assertEqual(execute.await_count, 1)
            grant = execute.await_args.kwargs["grant"]
            self.assertEqual(grant.actions, ("suspend_app",))
            self.assertEqual(grant.source, "approval")
            again = await self.post("/app/task/approve", {"approval_id": approval_id})
            self.assertEqual(again.status_code, 409)
            self.assertEqual(execute.await_count, 1)
            # Consent given earlier does not outlive the user's authorization.
            second = await (await self.post("/app/task/propose", {"goal": "暂停抖音"})).get_json()
            self.config["allowed_user_ids"] = "someone-else"
            removed = await self.post("/app/task/approve", {"approval_id": second["approval"]["approval_id"]})
            self.assertEqual(removed.status_code, 403)
            self.assertEqual((await removed.get_json())["error_code"], "authorization_changed")
            self.assertEqual(execute.await_count, 1)
    # -- chat-side approval

    async def test_chat_approval_runs_the_pending_task(self):
        await self._register()
        self.config.update(allowed_user_ids="owner",
                           task_execute_allowed_actions="suspend_app,unsuspend_app",
                           app_aliases_json=json.dumps({"抖音": "com.ss.android.ugc.aweme"}))
        await self.post("/app/task/propose", {"goal": "暂停抖音"})
        approval = next(iter(self.plugin._task_runs._approvals.values()))
        with patch.object(self.plugin._task_executor, "execute",
                          new=AsyncMock(side_effect=lambda run, **kw: run)) as execute:
            reply = await self.plugin._chat_task_decision(approval.subject, "批准")
        self.assertIsNotNone(reply)
        self.assertEqual(execute.await_count, 1)
        self.assertEqual(approval.status, "approved")

    async def test_chat_noise_is_not_an_approval(self):
        await self._register()
        await self.post("/app/task/propose", {"goal": "暂停抖音"})
        approval = next(iter(self.plugin._task_runs._approvals.values()))
        reply = await self.plugin._chat_task_decision(approval.subject, "今天天气不错")
        self.assertIsNone(reply)
        self.assertEqual(approval.status, "pending")

    async def test_a_goal_the_personal_phone_cannot_run_creates_no_proposal(self):
        """Going home or opening an app is a UI task on the Bot phone.

        Such a proposal used to be created and then always refused when the
        user approved it.
        """
        await self._register()
        self.config["enable_task_execute"] = True
        for goal in ("回到桌面", "打开哔哩哔哩"):
            with self.subTest(goal=goal):
                response = await self.post("/app/task/propose", {"goal": goal})
                self.assertEqual(response.status_code, 409)
                self.assertIn((await response.get_json())["error_code"],
                              {"personal_action_not_allowed", "nothing_to_approve"})
        self.assertEqual(self.plugin._task_runs.approvals(), [])
        self.assertNotIn("running", [row["status"] for row in self.plugin._task_runs.runs()],
                         "a refused goal must not stay listed as running")

    async def test_an_invalid_ttl_does_not_leave_a_run_running(self):
        await self._register()
        response = await self.post("/app/task/propose", {"goal": "暂停抖音", "ttl_seconds": "later"})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("running", [row["status"] for row in self.plugin._task_runs.runs()])

    async def test_a_proposal_made_while_offline_can_be_approved_once_the_phone_is_back(self):
        self.config["enable_task_execute"] = True
        self.config.update(allowed_user_ids="owner", enable_policy_tools=True,
                           task_execute_allowed_actions="suspend_app,unsuspend_app",
                           app_aliases_json=json.dumps({"抖音": "com.ss.android.ugc.aweme"}))
        # The tool lets the user ask while the phone is offline.
        event = types.SimpleNamespace(get_sender_id=lambda: "owner",
            unified_msg_origin="synthetic:FriendMessage:owner")
        asked = json.loads(await self.plugin.phone_app_policy(event, action="disable", package="抖音"))
        self.assertTrue(asked["awaiting_approval"], asked)
        await self._register()
        approval = self.plugin._task_runs.approval(asked["approval_id"])
        with patch.object(self.plugin._task_executor, "execute", new=AsyncMock(side_effect=lambda run, **kw: run)) as execute:
            # Before the fix this was refused with device_changed: the proposal
            # had recorded role revision 0 and the phone came back as 1.
            reply = await self.plugin._chat_task_decision("owner", "批准")
            execute.assert_awaited_once()
        self.assertNotIn("device_changed", reply)
        self.assertEqual(approval.status, "approved")
        self.assertEqual(self.plugin._task_runs.run(approval.run_id).device_id, "dev-1")

    async def test_llm_plan_stays_pending_until_approval(self):
        await self._register()
        self.config.update(enable_llm_task_planner=True, task_execute_allowed_actions="suspend_app,unsuspend_app",
                           app_aliases_json=json.dumps({"抖音": "com.ss.android.ugc.aweme", "快手": "com.kuaishou.nebula"}))
        provider = types.SimpleNamespace(text_chat=AsyncMock(return_value=types.SimpleNamespace(
            completion_text=json.dumps({"status": "ready", "steps": [
                {"action": "suspend_app", "args": {"package": "com.ss.android.ugc.aweme"}},
                {"action": "suspend_app", "args": {"package": "com.kuaishou.nebula"}}]}))))
        self.plugin.context.get_using_provider = lambda **kw: provider
        with patch.object(self.plugin._task_executor, "execute", new=AsyncMock()) as execute:
            response = await self.post("/app/task/propose", {"goal": "暂停抖音和快手"})
            data = await response.get_json()
            self.assertEqual(response.status_code, 200, data)
            self.assertEqual(data["run"]["status"], "waiting_approval")
            self.assertEqual(set(data["approval"]["actions"]), {"suspend_app"})
            self.assertEqual([s["action"] for s in data["run"]["steps"]], ["observe", "suspend_app", "suspend_app"])
            self.assertEqual(data["run"]["summary"]["planning"]["source"], "llm")
            execute.assert_not_awaited()

    async def test_llm_clarification_does_not_create_approval(self):
        await self._register()
        self.config["enable_llm_task_planner"] = True
        self.plugin.context.get_using_provider = lambda **kw: types.SimpleNamespace(text_chat=AsyncMock(return_value=types.SimpleNamespace(
            completion_text='{"status":"needs_clarification","question":"哪一个应用？"}')))
        response = await self.post("/app/task/propose", {"goal": "打开那个"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.plugin._task_runs.approvals(), [])

    async def test_llm_device_change_during_planning_is_rejected(self):
        await self._register()
        self.config["enable_llm_task_planner"] = True
        async def changed(**kw):
            self.plugin.device_app.registration = lambda: {"device_id": "replacement"}
            return types.SimpleNamespace(completion_text='{"status":"ready","steps":[{"action":"home"}]}')
        self.plugin.context.get_using_provider = lambda **kw: types.SimpleNamespace(text_chat=changed)
        response = await self.post("/app/task/propose", {"goal": "回桌面"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.plugin._task_runs.approvals(), [])

    async def test_model_unavailable_unknown_app_creates_no_active_run(self):
        await self._register()
        self.config["enable_llm_task_planner"] = True
        self.plugin.context.get_using_provider = lambda **kw: None
        response = await self.post("/app/task/propose", {"goal": "打开一个未知应用"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.plugin._task_runs.runs(), [])

    async def test_multistep_approval_counts_repeated_actions(self):
        await self._register()
        self.config.update(enable_llm_task_planner=True, allowed_user_ids="owner",
                           task_execute_allowed_actions="suspend_app,unsuspend_app")
        rows=[{"action":"suspend_app","args":{"package":"tv.danmaku.bili"}}, {"action":"unsuspend_app","args":{"package":"tv.danmaku.bili"}},
              {"action":"suspend_app","args":{"package":"tv.danmaku.bili"}}]
        self.plugin.context.get_using_provider = lambda **kw: types.SimpleNamespace(text_chat=AsyncMock(return_value=types.SimpleNamespace(
            completion_text=json.dumps({"status":"ready","steps":rows}))))
        for via_chat in (False, True):
            await self._approve_multistep(via_chat)

    async def _approve_multistep(self, via_chat):
        proposed = await (await self.post("/app/task/propose", {"goal": "暂停哔哩哔哩再恢复再暂停"})).get_json()
        with patch.object(self.plugin._task_executor, "execute", new=AsyncMock(side_effect=lambda run, **kw: run)) as execute:
            if via_chat:
                await self.plugin._chat_task_decision(proposed["approval"]["subject"], "批准")
            else:
                await self.post("/app/task/approve", {"approval_id": proposed["approval"]["approval_id"]})
            self.assertEqual(execute.await_args.kwargs["grant"].max_steps, 3)

    async def test_care_preview_always_forces_preview_for_allowed_private_target(self):
        self.config["allowed_user_ids"] = "owner"
        provider = types.SimpleNamespace(evaluate_care=AsyncMock(return_value={
            "evaluated": True, "preview": True, "sent": False, "outcome": "preview"}))
        with patch.object(self.plugin, "_companion_care", return_value=provider), \
             patch.object(self.plugin, "_care_device_fresh", return_value=True), \
             patch.object(self.plugin, "_care_targets", return_value=[
                 {"user_id": "owner", "umo": "bot:FriendMessage:owner"}]):
            response = await self.post("/app/care/preview", {"preview": False, "subject": "other"})
        self.assertEqual(response.status_code, 200)
        provider.evaluate_care.assert_awaited_once_with("owner", "bot:FriendMessage:owner", "owner", preview=True)

    async def test_care_preview_rejects_stale_or_unscoped_target_before_model(self):
        provider = types.SimpleNamespace(evaluate_care=AsyncMock())
        with patch.object(self.plugin, "_companion_care", return_value=provider), \
             patch.object(self.plugin, "_care_device_fresh", return_value=False):
            response = await self.post("/app/care/preview", {})
            self.assertEqual(response.status_code, 409)
        with patch.object(self.plugin, "_companion_care", return_value=provider), \
             patch.object(self.plugin, "_care_device_fresh", return_value=True), \
             patch.object(self.plugin, "_care_targets", return_value=[
                 {"user_id": "other", "umo": "bot:FriendMessage:other"}]):
            response = await self.post("/app/care/preview", {})
            self.assertEqual(response.status_code, 409)
        provider.evaluate_care.assert_not_awaited()
