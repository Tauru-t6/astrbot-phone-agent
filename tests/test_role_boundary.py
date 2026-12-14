"""R03: chat entry points and the Personal / Bot execution boundary."""
from __future__ import annotations

import asyncio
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
                    "health_connect_path", "bedtime_state_path"):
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

    async def test_legacy_adb_setting_does_not_change_personal_app_approval(self):
        self.config["allow_legacy_direct_phone_action"] = True
        result = await self.suspend_from_chat("phone_action")
        self.assertTrue(result["awaiting_approval"])
        self.assertEqual(self.writes(), [])

    async def test_chat_approval_does_not_depend_on_the_task_switch(self):
        """A suspension the user asked for is approved in chat, switch or not."""
        for task_execute in (False, True):
            with self.subTest(enable_task_execute=task_execute):
                self.config["enable_task_execute"] = task_execute
                result = await self.suspend_from_chat("phone_app_policy")
                approval = self.plugin._task_runs.approval(result["approval_id"])
                event = self.event()
                event.get_messages = lambda: [type("Reply", (), {"text": "批准"})()]
                await self.plugin.on_private_message(event)
                self.assertEqual(approval.status, "approved", "the reply must reach the proposal")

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

    async def test_only_an_approved_suspension_skips_the_phone_confirmation(self):
        """The phone asks again unless the server says a human already approved."""
        # A separate backend: the fixture replaces the registered phone's
        # execute() with a stub, and this test needs the real transport path.
        posted = []

        def http_json(url, token, method="GET", payload=None, timeout=15.0):
            if method != "POST":
                return {"success": True, "app_version": "0.6.1"}
            posted.append(payload)
            return {"type": "result", "schema_version": 1, "command_id": payload["command_id"],
                    "action": payload["action"], "success": True,
                    "output": json.dumps({"package": VIDEO, "state": "suspended", "verified": True})}

        backend = module.DeviceAppBackend(self.config, self.plugin._audit)
        backend._http_json = http_json
        backend.register({"device_id": "lab-phone", "base_url": "http://lab-phone:8260", "app_version": "0.6.1"})
        self.assertFalse(backend.relay_enabled())

        def flags():
            return [(envelope["action"], envelope["dangerous"], envelope.get("human_approved")) for envelope in posted]

        # Any ordinary caller: the phone asks again.
        backend.execute("suspend_app", {"package": VIDEO}, expected_binding=backend.binding())
        self.assertEqual(flags(), [("suspend_app", True, None)])

        # Only the executor's step of an approved run lifts the second request.
        posted.clear()
        backend.execute("suspend_app", {"package": VIDEO}, expected_binding=backend.binding(), human_approved=True)
        self.assertEqual(flags(), [("suspend_app", True, True)])

        # The exemption never spreads to any other action.
        posted.clear()
        backend.execute("send_notification", {"title": "x", "text": "y"}, expected_binding=backend.binding(),
                        human_approved=True)
        self.assertEqual(flags(), [("send_notification", True, None)])

        # The task action asks for that permission only inside an approved run.
        self.plugin.device_app = backend
        binding = backend.binding()
        in_run = {"package": VIDEO, "_expected_device_id": binding[0], "_expected_generation": binding[1]}
        self.config["enable_task_execute"] = False
        posted.clear()
        refused = await self.plugin._task_act("suspend_app", in_run)
        self.assertEqual(refused["error_code"], "disabled")
        self.assertEqual(posted, [], "nothing reaches the phone outside an approved run")
        token = module.CURRENT_TASK_BINDING.set(binding)
        try:
            # A run whose grant was issued by hand did not get the user's
            # approval, so it still depends on the task switch.
            unapproved = module.CURRENT_TASK_APPROVED.set(False)
            try:
                refused = await self.plugin._task_act("suspend_app", in_run)
            finally:
                module.CURRENT_TASK_APPROVED.reset(unapproved)
            self.assertEqual(refused["error_code"], "disabled")
            self.assertEqual(posted, [])
            approved = module.CURRENT_TASK_APPROVED.set(True)
            try:
                result = await self.plugin._task_act("suspend_app", in_run)
            finally:
                module.CURRENT_TASK_APPROVED.reset(approved)
            self.assertTrue(result["success"], result)
            self.assertEqual(flags(), [("suspend_app", True, True)])
        finally:
            module.CURRENT_TASK_BINDING.reset(token)

    async def test_policy_disable_for_a_protected_package_creates_no_proposal(self):
        self.config["app_aliases_json"] = json.dumps({"设置": "com.android.settings"})
        event = self.event()
        result = json.loads(await self.plugin.phone_app_policy(event, action="disable", package="com.android.settings"))
        self.assertFalse(result["success"], result)
        self.assertNotIn("approval_id", result)
        self.assertEqual(self.plugin._task_runs.approvals(), [])

    # ---------- odd arguments from the model

    INFINITE = (float("inf"), float("nan"))

    async def test_a_non_finite_number_never_crashes_a_tool(self):
        """A model may send inf or nan where a count was asked for.

        int(inf) raises OverflowError, which these tools did not catch, so
        the whole tool call failed instead of answering.
        """
        self.config.update(enable_health_tools=True, enable_usage_tool=True,
                           enable_location_tool=True, enable_reminder_tools=True)
        for value in self.INFINITE:
            with self.subTest(value=value):
                for name, kwargs in (
                    ("phone_health", {"days": value}),
                    ("phone_usage", {"days": value}),
                    ("phone_app_policy", {"action": "enable", "package": "抖音", "minutes": value}),
                ):
                    with self.subTest(tool=name):
                        reply = json.loads(await getattr(self.plugin, name)(self.event(), **kwargs))
                        self.assertFalse(reply["success"], reply)
                        self.assertIn("error", reply)
                # These two fall back to their default instead of refusing.
                with patch.object(self.plugin.device_app, "execute", return_value={
                        "success": True, "output": {"latitude": 31.2, "longitude": 121.5}}) as phone:
                    self.assertTrue(json.loads(await self.plugin.phone_location(
                        self.event(), timeout_seconds=value))["success"])
                    self.assertEqual(phone.call_args.args[1], {"high_accuracy": False, "include_address": False,
                                                               "timeout_seconds": 10})
                reminder = json.loads(await self.plugin.phone_reminder(
                    self.event(), action="add", text="test", minutes=value))
                self.assertTrue(reminder["success"], reminder)
                self.assertEqual(reminder["minutes"], 30)

    async def test_a_bedtime_given_as_a_number_does_not_crash(self):
        """The model passed the hour as a number instead of HH:MM."""
        self.config["enable_policy_tools"] = True
        reply = json.loads(await self.plugin.phone_bedtime(self.event(), action="set", time_text=30))
        self.assertFalse(reply["success"], reply)
        self.assertIn("no bedtime found", reply["error"])

    async def test_a_huge_number_is_brought_into_range_instead_of_crashing(self):
        self.config.update(enable_health_tools=True, enable_policy_tools=True)
        # No health database is configured here, so the answer is a plain
        # "not configured" error rather than a crash.
        reply = json.loads(await self.plugin.phone_health(self.event(), days=10 ** 400))
        self.assertFalse(reply["success"], reply)
        self.assertIn("not configured", reply["error"])
        reply = json.loads(await self.plugin.phone_app_policy(
            self.event(), action="disable", package="抖音", minutes=10 ** 400))
        self.assertTrue(reply["awaiting_approval"], reply)

    # ---------- suspending the whole guard list

    async def test_suspending_the_video_apps_is_one_approvable_proposal(self):
        """The tool description used to point at suspend_video_apps, which
        could neither run nor be approved."""
        self.config["sleep_guard_packages"] = f"{VIDEO},com.example.other"
        reply = json.loads(await self.plugin.phone_action(self.event(), action="suspend_video_apps"))
        self.assertTrue(reply["awaiting_approval"], reply)
        self.assertEqual(self.writes(), [], "nothing is suspended before approval")
        self.assertEqual(reply["packages"], sorted([VIDEO, "com.example.other"]))
        approval = self.plugin._task_runs.approval(reply["approval_id"])
        run = self.plugin._task_runs.run(approval.run_id)
        self.assertEqual(sorted(step.args["package"] for step in run.steps if step.action == "suspend_app"),
                         sorted([VIDEO, "com.example.other"]))

    async def test_restoring_the_video_apps_lifts_every_hold(self):
        """An explicit request to restore all of them outranks night guard."""
        self.config["sleep_guard_packages"] = VIDEO
        suspended = self.fake_phone()
        await self.plugin._execute_app_policy(VIDEO, "disable", source="night_guard")
        await self.plugin._execute_app_policy(VIDEO, "disable", source="bedtime")
        self.plugin._bedtime["owner"] = {"status": "enforced", "packages": [VIDEO]}
        with patch.object(self.plugin, "_apply_app_policy", wraps=self.plugin._apply_app_policy) as apply:
            reply = json.loads(await self.plugin.phone_action(self.event(), action="unsuspend_video_apps"))
        apply.assert_awaited_once()
        self.assertFalse(self.plugin._bedtime_public("owner"))
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["restored"], [VIDEO])
        self.assertEqual(suspended, set())
        self.assertEqual(self.plugin._policy_leases, {})

    async def test_restoring_the_video_apps_reports_what_stayed_suspended(self):
        self.config["sleep_guard_packages"] = VIDEO
        self.fake_phone()
        with patch.object(self.plugin, "_apply_app_policy", new=AsyncMock(
                return_value={"success": False, "error": "phone offline"})):
            reply = json.loads(await self.plugin.phone_action(self.event(), action="unsuspend_video_apps"))
        self.assertFalse(reply["success"], reply)
        self.assertEqual(reply["failed"], [VIDEO])
        self.assertEqual(reply["restored"], [])

    # ---------- the tool descriptions match what the tools do

    async def test_descriptions_do_not_promise_direct_suspension(self):
        """A model that follows the description must get what it describes."""
        action_doc = self.plugin.phone_action.__doc__
        self.assertNotIn("you do not need to keep asking permission", action_doc)
        self.assertIn("awaiting_approval=true", action_doc)
        self.assertNotIn("回到桌面", self.plugin.phone_task_propose.__doc__,
                         "the Personal phone cannot go home any more")

    # ---------- an approved suspension is tracked like every other one

    def fake_phone(self):
        """A phone that remembers which apps are suspended and answers status."""
        state = self.suspended = set()

        async def apply(package, action, **_kwargs):
            if action == "disable":
                state.add(package)
            else:
                state.discard(package)
            return {"success": True, "verified": True, "package": package, "action": action}

        async def quick_status(*_args, **_kwargs):
            return {"success": True, "output": {
                "foreground_package": "com.example.launcher" if not state else sorted(state)[0],
                "shizuku_ready": True, "screen_interactive": True, "reported_at": time.time()}}

        for patcher in (patch.object(self.plugin, "_apply_app_policy", new=apply),
                        patch.object(self.plugin, "_task_observe_live", new=quick_status)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return state

    async def approve_from_chat(self, minutes=30):
        result = json.loads(await self.plugin.phone_app_policy(
            self.event(), action="disable", package="抖音", minutes=minutes))
        self.assertTrue(result["awaiting_approval"], result)
        return await self.plugin._chat_task_decision("owner", "批准")

    async def say_in_private(self, text):
        event = self.event()
        event.get_messages = lambda: [type("Reply", (), {"text": text})()]
        await self.plugin.on_private_message(event)

    async def test_an_approved_suspension_is_tracked_and_released_by_the_release_words(self):
        """A chat-approved suspension used to skip the lease bookkeeping.

        Its duration was ignored and "解除限制" could not lift it.
        """
        self.config["enable_task_execute"] = False
        suspended = self.fake_phone()
        self.assertIn("照做了", await self.approve_from_chat())
        self.assertEqual(suspended, {VIDEO})
        self.assertIn(module.CHAT_APPROVAL_SOURCE, self.plugin._policy_leases.get(VIDEO, {}),
                      "the suspension has an owner")
        self.assertIn(VIDEO, self.plugin._guard_suspended)
        await self.say_in_private("解除限制")
        self.assertEqual(suspended, set())
        self.assertEqual(self.plugin._policy_leases, {})

    async def test_an_approved_temporary_suspension_schedules_its_restore(self):
        self.config["enable_task_execute"] = False
        self.fake_phone()
        self.assertIn("照做了", await self.approve_from_chat(minutes=30))
        lease = self.plugin._policy_leases[VIDEO][module.CHAT_APPROVAL_SOURCE]
        self.assertIsNotNone(lease.until, "30 minutes must schedule one restore")
        self.assertIsNotNone(lease.task)

    async def test_the_night_guard_cannot_lift_an_approved_suspension(self):
        self.config["enable_task_execute"] = False
        suspended = self.fake_phone()
        await self.plugin._execute_app_policy(VIDEO, "disable", source="night_guard")
        self.assertIn("照做了", await self.approve_from_chat())
        result = await self.plugin._execute_app_policy(VIDEO, "enable", source="night_guard")
        self.assertEqual(result["mode"], "still_suspended")
        self.assertEqual(suspended, {VIDEO}, "the user's own suspension is still in force")

    async def test_releasing_an_approved_suspension_leaves_the_night_guard_one_alone(self):
        self.config["enable_task_execute"] = False
        suspended = self.fake_phone()
        await self.plugin._execute_app_policy(VIDEO, "disable", source="night_guard")
        self.assertIn("照做了", await self.approve_from_chat())
        await self.say_in_private("解除限制")
        self.assertEqual(suspended, {VIDEO}, "the guard's suspension is still in force")
        self.assertEqual(sorted(self.plugin._policy_leases[VIDEO]), ["night_guard"])

    # ---------- confirming a suspension from a group chat

    def group_event(self, text):
        return types.SimpleNamespace(unified_msg_origin="qq:GroupMessage:10086",
                                     get_sender_id=lambda: "owner", send=AsyncMock(),
                                     get_messages=lambda: [types.SimpleNamespace(text=text)])

    async def group_code(self):
        """Propose a suspension in a group and return the code sent to private chat."""
        self.config["enable_task_execute"] = True
        sent = self.group_event("暂停抖音")
        with patch.object(module.secrets, "randbelow", return_value=246810):
            reply = json.loads(await self.plugin.phone_app_policy(sent, action="disable", package="抖音"))
        await asyncio.sleep(0)  # the code is sent by a task that this call only starts
        self.assertEqual(sent.send.await_count, 0, "nothing is said in the group")
        return "246810", reply["approval_id"]

    async def test_a_group_code_approves_a_suspension_without_the_task_switch(self):
        """The code is issued for a suspension whatever the switch says.

        The group handler used to return early with the switch off, so the
        right code was silently ignored.
        """
        code, approval_id = await self.group_code()
        self.config["enable_task_execute"] = False
        self.calls.clear()
        sent = self.group_event(code)
        await self.plugin.on_group_message(sent)
        self.assertEqual(self.plugin._task_runs.approval(approval_id).status, "approved")
        self.assertEqual(self.writes(), [("personal-1", "suspend_app")])
        sent.send.assert_awaited_once()

    async def test_a_wrong_code_does_not_consume_the_right_one(self):
        """Any six-digit message used to erase the pending confirmation."""
        code, approval_id = await self.group_code()
        sent = self.group_event("111111")
        await self.plugin.on_group_message(sent)
        self.assertEqual(self.plugin._task_runs.approval(approval_id).status, "pending")
        sent.send.assert_awaited_once()
        await self.plugin.on_group_message(self.group_event(code))
        self.assertEqual(self.plugin._task_runs.approval(approval_id).status, "approved")

    async def test_a_used_or_expired_code_stops_working(self):
        """A code is accepted once; afterwards it is dropped like an expired one."""
        code, approval_id = await self.group_code()
        await self.plugin.on_group_message(self.group_event(code))
        self.assertEqual(self.plugin._task_runs.approval(approval_id).status, "approved")
        self.calls.clear()
        await self.plugin.on_group_message(self.group_event(code))
        self.assertEqual(self.writes(), [], "the same code must not suspend anything twice")

        code, approval_id = await self.group_code()
        store = self.plugin.__dict__["_group_codes"]
        store[next(iter(store))]["expires"] = time.time() - 1
        sent = self.group_event(code)
        await self.plugin.on_group_message(sent)
        self.assertEqual(self.plugin._task_runs.approval(approval_id).status, "pending")
        self.assertEqual(len(self.plugin.__dict__["_group_codes"]), 0, "an expired code is dropped")
        self.assertEqual(sent.send.await_count, 0, "an expired code is ignored silently")


if __name__ == "__main__":
    unittest.main()
