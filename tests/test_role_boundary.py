"""R03: chat entry points and the Personal / Bot execution boundary."""
from __future__ import annotations

import base64
import json
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import test_app_api as fixture

module = fixture.module
VIDEO = "com.ss.android.ugc.aweme"


class RoleBoundaryTests(unittest.IsolatedAsyncioTestCase):
    """Every chat entry point, with task execution on and off."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config = {"enabled": True, "control_backend": "app", "allowed_user_ids": "owner",
                       "enable_task_execute": False, "enable_policy_tools": True,
                       "app_aliases_json": json.dumps({"抖音": VIDEO})}
        for key in ("reminders_path", "app_state_path", "audit_log_path", "tasks_path", "policy_state_path",
                    "notification_path", "task_runs_path", "night_guard_state_path", "care_status_path",
                    "health_connect_path"):
            self.config[key] = str(Path(self.temp.name) / (key + ".json"))
        from quart import Quart
        self.app = Quart(__name__ + self.temp.name)
        context = types.SimpleNamespace(send_message=AsyncMock())
        context.register_web_api = lambda path, handler, methods, desc: self.app.add_url_rule(
            path, str(len(self.app.view_functions)), handler, methods=methods)
        with patch.object(module.PhoneAgentPlugin, "_warm_device_route"):
            self.plugin = module.PhoneAgentPlugin(context, self.config)
        self.client = self.app.test_client()
        self.calls = []
        await self.register("personal-1", "personal")

    async def asyncTearDown(self):
        await self.plugin.terminate()
        self.temp.cleanup()

    async def register(self, device_id, kind):
        """Pair one phone and replace its transport with a recording stub."""
        response = await self.client.post("/astrbot_plugin_phone_agent/device/register",
            json={"device_id": device_id, "device_kind": kind, "app_version": "0.6.0"})
        self.assertEqual(response.status_code, 200, await response.get_data(as_text=True))
        backend = self.plugin._devices.backend(device_id)

        def execute(action, args=None, timeout=None, **kwargs):
            self.calls.append((device_id, action))
            output = {"foreground_package": VIDEO, "shizuku_ready": True,
                      "screen_interactive": True, "reported_at": time.time()}
            if action == "screenshot":
                raw = b"\xff\xd8fake"
                output = {"width": 8, "height": 6, "bytes": len(raw),
                          "data_base64": base64.b64encode(raw).decode()}
            return {"success": True, "verified": True, "package": (args or {}).get("package"), "output": output}
        backend.execute = execute
        return backend

    def event(self):
        return types.SimpleNamespace(unified_msg_origin="qq:FriendMessage:owner",
                                     get_sender_id=lambda: "owner", send=AsyncMock())

    def writes(self):
        """Commands that could change a phone or read its screen."""
        return [call for call in self.calls if call[1] not in {"quick_status", "status"}]

    async def suspend_from_chat(self, tool):
        if tool == "phone_app_policy":
            return json.loads(await self.plugin.phone_app_policy(
                self.event(), action="disable", package="抖音", minutes=30))
        return json.loads(await self.plugin.phone_action(self.event(), action="suspend_app", package="抖音"))

    async def test_suspension_from_chat_is_always_a_proposal(self):
        for task_execute in (False, True):
            for tool in ("phone_app_policy", "phone_action"):
                with self.subTest(enable_task_execute=task_execute, tool=tool):
                    self.config["enable_task_execute"] = task_execute
                    self.calls.clear()
                    result = await self.suspend_from_chat(tool)
                    self.assertTrue(result["awaiting_approval"], result)
                    self.assertEqual(self.writes(), [], "nothing may reach a phone before approval")
                    approval = self.plugin._task_runs.approval(result["approval_id"])
                    self.assertEqual(approval.actions, ("suspend_app",))
                    self.assertEqual(approval.packages, (VIDEO,))
                    self.assertEqual(approval.subject, "owner")
                    # The returned id is real: approving it runs exactly one suspension.
                    with patch.object(self.plugin, "_apply_app_policy", new=AsyncMock(
                            return_value={"success": True, "verified": True, "package": VIDEO})) as apply:
                        reply = await self.plugin._chat_task_decision("owner", "批准")
                    self.assertIsNotNone(reply)
                    self.assertEqual(apply.await_count, 1, "approving must deliver exactly one suspension")

    async def test_one_of_two_authorized_users_cannot_approve_the_others_proposal(self):
        self.config["allowed_user_ids"] = "owner,other"
        result = await self.suspend_from_chat("phone_app_policy")
        approval = self.plugin._task_runs.approval(result["approval_id"])
        self.assertEqual(approval.subject, "owner")
        self.assertIsNone(self.plugin._task_runs.pending_for("other"))
        self.assertIsNone(await self.plugin._chat_task_decision("other", "批准"))
        self.assertEqual(approval.status, "pending")

    async def test_restoring_an_app_stays_direct(self):
        """Releasing a suspension is the one policy change that needs no approval."""
        self.config["enable_task_execute"] = True
        self.plugin._guard_suspended.add(VIDEO)
        with patch.object(self.plugin, "_apply_app_policy", new=AsyncMock(
                return_value={"success": True, "verified": True, "package": VIDEO})) as apply:
            policy = json.loads(await self.plugin.phone_app_policy(self.event(), action="enable", package="抖音"))
            action = json.loads(await self.plugin.phone_action(self.event(), action="unsuspend_app", package="抖音"))
            self.assertTrue(policy["success"], policy)
            self.assertTrue(action["success"], action)
        self.assertEqual(apply.await_count, 2)
        self.assertEqual(self.plugin._task_runs.approvals(), [])

    async def test_stale_fixed_task_is_refused_at_approval_time(self):
        """A pre-upgrade proposal for a control action must not reach the Personal phone."""
        self.config["enable_task_execute"] = True
        self.config["task_execute_allowed_actions"] = "open_app,home,back,suspend_app,unsuspend_app"
        for via_chat in (False, True):
            with self.subTest(via_chat=via_chat):
                run = module.PhoneTaskRun.new("回到桌面", subject="owner", device_id="personal-1")
                run.add_step("observe")
                run.add_step("home")
                approval = module.ApprovalRequest.create(
                    run_id=run.run_id, subject="owner", device_id="personal-1", actions=["home"], ttl_seconds=120)
                run.transition(module.RUN_WAITING_APPROVAL)
                self.plugin._task_runs.add_run(run)
                self.plugin._task_runs.add_approval(approval)
                self.calls.clear()
                if via_chat:
                    reply = await self.plugin._chat_task_decision("owner", "批准")
                    self.assertIn("Bot", reply)
                else:
                    response = await self.client.post("/astrbot_plugin_phone_agent/app/task/approve",
                                                      json={"approval_id": approval.approval_id})
                    self.assertEqual(response.status_code, 409)
                    self.assertEqual((await response.get_json())["error_code"], "personal_action_not_allowed")
                self.assertEqual(self.writes(), [])
                self.assertEqual(approval.status, "rejected")
                self.assertEqual(run.status, "cancelled")

    async def test_fixed_task_runner_refuses_bot_only_actions_on_personal(self):
        """The per-write check also covers runs resumed without a fresh approval."""
        self.config["enable_task_execute"] = True
        self.config["task_execute_allowed_actions"] = "home"
        result = await self.plugin._task_act("home", {})
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "personal_action_not_allowed")
        self.assertEqual(self.writes(), [])

    async def test_chat_screenshot_only_reaches_the_bot_phone(self):
        self.config["enable_screenshot_tool"] = True
        result = json.loads(await self.plugin.phone_screenshot(self.event(), caption="看看"))
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "bot_device_required")
        self.assertEqual(self.calls, [], "the Personal phone never receives a screenshot command")
        await self.register("bot-1", "bot")
        self.calls.clear()
        result = json.loads(await self.plugin.phone_screenshot(self.event(), caption="看看"))
        self.assertTrue(result["success"], result)
        self.assertEqual(self.writes(), [("bot-1", "screenshot")])

    async def test_care_scheduler_stops_calling_the_bridge_after_revocation(self):
        """R15: three ways to withdraw consent; none may reach the companion bridge."""
        self.plugin._night_guard_states["owner"] = {"phase": "watching", "session": "qq:FriendMessage:owner"}
        self.plugin.device_app.record_device_status({"device_id": "personal-1", "reported_at": time.time()})
        bridge = types.SimpleNamespace(evaluate_care=AsyncMock(return_value={"evaluated": False}))
        self.plugin._companion_care = lambda: bridge
        await self.plugin._autonomy_tick()
        self.assertEqual(bridge.evaluate_care.await_count, 1, "the authorized baseline must reach the bridge")
        for name, revoke in (
            ("scheduler switched off", lambda: self.config.update(enable_autonomy_scheduler=False)),
            ("plugin switched off", lambda: self.config.update(enabled=False)),
            ("user removed from the allowlist", lambda: self.config.update(allowed_user_ids="someone-else")),
        ):
            with self.subTest(name=name):
                self.config.update(enabled=True, enable_autonomy_scheduler=True, allowed_user_ids="owner")
                await self.plugin._autonomy_tick()
                before = bridge.evaluate_care.await_count
                revoke()
                await self.plugin._autonomy_tick()
                self.assertEqual(bridge.evaluate_care.await_count, before, name)

    async def test_care_targets_exclude_unauthorized_users(self):
        self.config["allowed_user_ids"] = "owner"
        self.plugin._night_guard_states = {
            "owner": {"session": "qq:FriendMessage:owner"},
            "stranger": {"session": "qq:FriendMessage:stranger"},
            "group": {"session": "qq:GroupMessage:owner"},
        }
        self.assertEqual([target["user_id"] for target in self.plugin._care_targets()], ["owner"])

    async def test_policy_disable_for_a_protected_package_creates_no_proposal(self):
        self.config["app_aliases_json"] = json.dumps({"设置": "com.android.settings"})
        event = self.event()
        result = json.loads(await self.plugin.phone_app_policy(event, action="disable", package="com.android.settings"))
        self.assertFalse(result["success"], result)
        self.assertFalse(result["success"], result)
        self.assertNotIn("approval_id", result)
        self.assertEqual(self.plugin._task_runs.approvals(), [])


if __name__ == "__main__":
    unittest.main()
