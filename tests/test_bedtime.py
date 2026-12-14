"""A bedtime the user asks for: the phone is suspended only after an explicit yes."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Loading the plugin module stubs the AstrBot host while it imports its
# mixins; the stub is gone afterwards, so the mixin is reached through it.
import test_app_api as fixture  # noqa: E402

module = fixture.module

USER = "owner"
VIDEO = "com.ss.android.ugc.aweme"


class BedtimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.first_time = (datetime.now() + timedelta(hours=1)).strftime("%H:%M")
        self.config = {"enabled": True, "control_backend": "app", "allowed_user_ids": USER,
                       "enable_policy_tools": True, "night_guard_dry_run": True,
                       "night_guard_packages": "抖音"}
        for key in ("reminders_path", "app_state_path", "audit_log_path", "tasks_path", "policy_state_path",
                    "notification_path", "task_runs_path", "night_guard_state_path", "care_status_path",
                    "health_connect_path", "bedtime_state_path"):
            self.config[key] = str(Path(self.temp.name) / (key + ".json"))
        context = fixture.types.SimpleNamespace(send_message=AsyncMock())
        context.register_web_api = lambda *args, **kwargs: None
        with patch.object(module.PhoneAgentPlugin, "_warm_device_route"):
            self.plugin = module.PhoneAgentPlugin(context, self.config)
        self.addAsyncCleanup(self.plugin.terminate)
        self.policy = AsyncMock(return_value={"success": True, "verified": True, "package": VIDEO})
        self.send = AsyncMock(return_value=(True, ""))
        patchers = [
            patch.object(self.plugin, "_execute_app_policy", new=self.policy),
            patch.object(self.plugin, "_send_proactive_message", new=self.send),
        ]
        for patcher in patchers:
            value = patcher.start()
            self.addCleanup(patcher.stop)
            if patcher.attribute == "_execute_app_policy":
                self.policy = value
        self.policy.side_effect = self._policy_result
        self._policy_ok = True

    def _policy_result(self, package, action, *args, **kwargs):
        if not self._policy_ok:
            return {"success": False, "error": "shizuku_unavailable"}
        return {"success": True, "verified": True, "package": package,
                "action": "disable" if action == "disable" else "enable"}

    def event(self, text):
        return fixture.types.SimpleNamespace(unified_msg_origin="qq:FriendMessage:owner",
                                             get_sender_id=lambda: USER, send=AsyncMock(),
                                             get_messages=lambda: [fixture.types.SimpleNamespace(text=text)])

    async def arrange_asking(self):
        """An agreement whose question has just been sent."""
        self.plugin._night_guard_states[USER] = {"session": "qq:FriendMessage:owner"}
        await self.plugin.phone_bedtime(self.event("我12点睡"), action="set", time_text=self.first_time)
        agreement = self.plugin._bedtime[USER]
        agreement.update(status="asking", asked_at=time.time())
        self.plugin._bedtime_save()

    # ---------- setting

    async def test_setting_an_agreement_touches_nothing(self):
        result = json.loads(await self.plugin.phone_bedtime(self.event("我12点睡"), action="set", time_text=self.first_time))
        self.assertTrue(result["success"], result)
        self.assertEqual(self.plugin._bedtime[USER]["status"], "scheduled")
        self.policy.assert_not_awaited()
        self.send.assert_not_awaited()
        self.assertIn("先问你", result["message"])

    async def test_a_time_that_is_too_close_is_refused(self):
        # HH:MM only names a minute, so the check is made against the clock
        # rather than against a wall-clock second that keeps moving.
        soon = datetime.now().replace(second=0, microsecond=0)
        with patch.object(self.plugin, "_bedtime_when", return_value=soon):
            result = json.loads(await self.plugin.phone_bedtime(self.event("马上睡"), action="set", time_text="00:00"))
        self.assertFalse(result["success"], result)
        self.assertEqual(self.plugin._bedtime, {})
        with patch.object(self.plugin, "_bedtime_when", return_value=soon + timedelta(minutes=5)):
            result = json.loads(await self.plugin.phone_bedtime(self.event("稍后睡"), action="set", time_text="00:02"))
        self.assertTrue(result["success"], result)

    async def test_setting_again_moves_the_agreement(self):
        second_time = (datetime.now() + timedelta(hours=2)).strftime("%H:%M")
        await self.plugin.phone_bedtime(self.event("我12点睡"), action="set", time_text=self.first_time)
        result = json.loads(await self.plugin.phone_bedtime(self.event("改时间"), action="set", time_text=second_time))
        self.assertTrue(result["success"], result)
        self.assertEqual(len(self.plugin._bedtime), 1)
        due = datetime.fromtimestamp(self.plugin._bedtime[USER]["due"])
        self.assertEqual(due.strftime("%H:%M"), second_time)

    # ---------- the agreed time

    async def test_the_phone_is_asked_at_the_agreed_time(self):
        await self.plugin.phone_bedtime(self.event("我12点睡"), action="set", time_text=self.first_time)
        self.plugin._bedtime[USER]["due"] = time.time() - 1
        self.plugin._night_guard_states[USER] = {"session": "qq:FriendMessage:owner"}
        self.plugin._bedtime_stop(USER)
        asked = asyncio.ensure_future(self.plugin._bedtime_ask(USER))
        await asked
        self.send.assert_awaited_once()
        self.assertIn("暂停", self.send.await_args.args[1])
        self.assertEqual(self.plugin._bedtime[USER]["status"], "asking")
        # Asking is not suspending.
        self.policy.assert_not_awaited()

    async def test_an_undeliverable_question_never_suspends(self):
        self.send.side_effect = None
        self.send.return_value = (False, "host_rejected_delivery")
        await self.plugin.phone_bedtime(self.event("我12点睡"), action="set", time_text=self.first_time)
        self.plugin._bedtime[USER]["due"] = time.time() - 1
        self.plugin._bedtime_stop(USER)
        self.assertFalse(await self.plugin._bedtime_ask(USER))
        self.assertEqual(self.plugin._bedtime[USER]["status"], "scheduled")
        self.policy.assert_not_awaited()

    async def test_no_answer_means_no_suspension(self):
        await self.arrange_asking()
        agreement = self.plugin._bedtime[USER]
        with patch.object(module.asyncio, "sleep", new=AsyncMock()):
            await self.plugin._bedtime_wait_answer(USER)
        self.assertNotIn(USER, self.plugin._bedtime)
        self.policy.assert_not_awaited()

    # ---------- the answer

    async def test_a_yes_suspends_the_video_apps_once(self):
        await self.arrange_asking()
        reply = await self.plugin._bedtime_on_message(USER, "好")
        self.assertIn("已暂停 1", reply)
        self.assertIn("解除限制", reply)
        self.policy.assert_awaited_once()
        self.assertEqual(self.policy.await_args.args, (VIDEO, "disable"))
        self.assertRegex(self.policy.await_args.kwargs.get("source"), r"^bedtime-[0-9a-f]{24}$")
        self.assertEqual(self.plugin._bedtime[USER]["status"], "enforced")
        self.assertEqual(self.plugin._bedtime[USER]["packages"], [VIDEO])

    async def test_a_no_leaves_the_phone_alone(self):
        await self.arrange_asking()
        reply = await self.plugin._bedtime_on_message(USER, "不用了")
        self.assertIn("不暂停", reply)
        self.assertNotIn(USER, self.plugin._bedtime)
        self.policy.assert_not_awaited()

    async def test_ordinary_chat_during_the_question_is_not_an_answer(self):
        await self.arrange_asking()
        for message in ("好耶今晚看球", "好的我去洗澡了", "今天好累啊", "可以给我讲个故事吗"):
            with self.subTest(message=message):
                self.assertIsNone(await self.plugin._bedtime_on_message(USER, message))
        self.assertEqual(self.plugin._bedtime[USER]["status"], "asking")
        self.policy.assert_not_awaited()

    async def test_a_yes_counts_only_while_the_question_is_waiting(self):
        # No agreement at all: a "好" is just chat.
        self.assertIsNone(await self.plugin._bedtime_on_message(USER, "好"))
        # Waiting for the time, not asking yet: still just chat.
        await self.plugin.phone_bedtime(self.event("我12点睡"), action="set", time_text=self.first_time)
        self.assertIsNone(await self.plugin._bedtime_on_message(USER, "好"))
        # Already enforced: a "好" does not suspend a second time.
        await self.arrange_asking()
        await self.plugin._bedtime_on_message(USER, "好")
        self.policy.reset_mock()
        self.assertIsNone(await self.plugin._bedtime_on_message(USER, "好"))
        self.policy.assert_not_awaited()

    async def test_a_failed_suspension_is_not_reported_as_done(self):
        await self.arrange_asking()
        self._policy_ok = False
        reply = await self.plugin._bedtime_on_message(USER, "好")
        self.assertIn("没有成功", reply)
        self.assertNotIn(USER, self.plugin._bedtime)

    # ---------- release

    async def test_release_restores_exactly_what_was_suspended(self):
        await self.arrange_asking()
        await self.plugin._bedtime_on_message(USER, "好")
        result = await self.plugin._bedtime_release(USER)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["restored"], [VIDEO])
        self.assertEqual(self.policy.await_args.args, (VIDEO, "enable"))
        self.assertRegex(self.policy.await_args.kwargs.get("source"), r"^bedtime-[0-9a-f]{24}$")
        self.assertNotIn(USER, self.plugin._bedtime)

    async def test_release_keeps_the_record_while_an_app_stays_held(self):
        await self.arrange_asking()
        await self.plugin._bedtime_on_message(USER, "好")
        self._policy_ok = False
        result = await self.plugin._bedtime_release(USER)
        self.assertFalse(result["success"])
        self.assertEqual(self.plugin._bedtime[USER]["packages"], [VIDEO])

    async def test_release_without_an_enforced_agreement_does_nothing(self):
        result = await self.plugin._bedtime_release(USER)
        self.assertFalse(result["success"])
        self.policy.assert_not_awaited()

    # ---------- cancel and move while waiting

    async def test_cancel_and_move_by_chat(self):
        await self.plugin.phone_bedtime(self.event("我12点睡"), action="set", time_text=self.first_time)
        reply = await self.plugin._bedtime_on_message(USER, "改成一点")
        self.assertIn("01:00", reply)
        reply = await self.plugin._bedtime_on_message(USER, "今晚不用了")
        self.assertIn("不问了", reply)
        self.assertNotIn(USER, self.plugin._bedtime)

    async def test_cancel_tool_reports_when_nothing_is_waiting(self):
        result = json.loads(await self.plugin.phone_bedtime(self.event("取消"), action="cancel"))
        self.assertFalse(result["success"])

    # ---------- persistence

    async def test_future_agreement_is_rescheduled_after_restart(self):
        result = self.plugin._bedtime_set(USER, "qq:FriendMessage:owner", datetime.now() + timedelta(hours=3))
        self.plugin._bedtime_load()
        self.plugin._bedtime_start_loaded()
        self.assertEqual(self.plugin._bedtime[USER]["due"], result["due"])
        self.assertFalse(self.plugin._bedtime_tasks[USER].done())
        self.send.assert_not_awaited()

    async def test_restart_keeps_original_answer_deadline_and_rejects_late_yes(self):
        await self.arrange_asking()
        self.plugin._bedtime_load()
        self.plugin._bedtime_start_loaded()
        self.assertEqual(self.plugin._bedtime[USER]["status"], "asking")
        self.plugin._bedtime[USER]["asked_at"] -= 601
        self.assertIsNone(await self.plugin._bedtime_on_message(USER, "好"))
        self.policy.assert_not_awaited()
        self.send.assert_not_awaited()

    async def test_old_timer_cannot_cancel_a_new_question(self):
        await self.arrange_asking()
        old = self.plugin._bedtime[USER]
        await self.arrange_asking()
        with patch.object(module.asyncio, "sleep", new=AsyncMock()):
            await self.plugin._bedtime_wait_answer(USER, old)
        self.assertEqual(self.plugin._bedtime[USER]["status"], "asking")

    async def test_repeated_yes_and_rescheduling_cannot_lose_a_suspension(self):
        await self.arrange_asking()
        await asyncio.gather(*(self.plugin._bedtime_on_message(USER, "好") for _ in range(2)))
        self.policy.assert_awaited_once()
        self.assertFalse(self.plugin._bedtime_set(USER, "qq:FriendMessage:owner", datetime.now())["success"])
        self.assertFalse(self.plugin._bedtime_cancel(USER)["success"])
        self.assertTrue((await self.plugin._bedtime_release(USER))["success"])

    async def test_two_users_release_only_their_own_lease(self):
        self.config["allowed_user_ids"] = "owner,second"
        await self.arrange_asking()
        self.plugin._bedtime["second"] = dict(self.plugin._bedtime[USER], session="qq:FriendMessage:second")
        with patch.object(self.plugin, "_execute_app_policy", module.PhoneAgentPlugin._execute_app_policy.__get__(self.plugin)), \
                patch.object(self.plugin, "_apply_app_policy", new=self.policy):
            for user in (USER, "second"):
                await self.plugin._bedtime_on_message(user, "好")
            self.assertEqual(len(self.plugin._policy_leases[VIDEO]), 2)
            self.plugin._bedtime_load()
            first = await self.plugin._bedtime_release(USER)
            self.assertEqual(first["restored"], [])
            self.assertEqual(first["still_held"], [VIDEO])
            self.assertEqual(len(self.plugin._policy_leases[VIDEO]), 1)
            self.assertEqual((await self.plugin._bedtime_release("second"))["restored"], [VIDEO])
            self.assertNotIn(VIDEO, self.plugin._policy_leases)
            self.assertEqual(sum(call.args[1] == "enable" for call in self.policy.await_args_list), 1)

    async def test_migration_of_a_legacy_rescheduled_suspension(self):
        await self.arrange_asking()
        self.plugin._bedtime[USER].update(status="scheduled", packages=[VIDEO])
        self.plugin._bedtime_save()
        self.plugin._policy_leases[VIDEO] = {"bedtime": module._PolicyLease(source="bedtime")}
        self.plugin._bedtime_load()
        self.assertEqual(self.plugin._bedtime[USER]["status"], "enforced")
        await self.plugin._bedtime_release(USER)
        self.policy.assert_awaited_once_with(VIDEO, "enable", source="bedtime")

    async def test_preparation_failure_never_dispatches_a_suspension(self):
        await self.arrange_asking()
        with patch.dict(self.plugin._bedtime_answer_locked.__globals__, write_json_atomic=unittest.mock.Mock(side_effect=OSError())):
            self.assertIn("未执行", await self.plugin._bedtime_on_message(USER, "好"))
        self.policy.assert_not_awaited()
        self.assertEqual(self.plugin._bedtime[USER]["status"], "asking")

    async def test_policy_opt_out_while_waiting_seals_the_question(self):
        await self.arrange_asking()
        self.config["enable_policy_tools"] = False
        self.assertIsNone(await self.plugin._bedtime_on_message(USER, "好"))
        self.assertNotIn(USER, self.plugin._bedtime)
        self.policy.assert_not_awaited()

    async def test_a_suspension_survives_a_restart_and_a_stale_question_does_not(self):
        await self.arrange_asking()
        await self.plugin._bedtime_on_message(USER, "好")
        self.plugin._bedtime[USER + "-other"] = {"status": "scheduled", "due": time.time() - 3600,
                                                 "session": "qq:FriendMessage:x"}
        self.plugin._bedtime_save()
        self.plugin._bedtime = {}
        self.plugin._bedtime_load()
        self.assertEqual(self.plugin._bedtime[USER]["status"], "enforced")
        self.assertNotIn(USER + "-other", self.plugin._bedtime)

    async def test_another_user_cannot_answer(self):
        await self.arrange_asking()
        self.assertIsNone(await self.plugin._bedtime_on_message("stranger", "好"))
        self.assertEqual(self.plugin._bedtime[USER]["status"], "asking")
        self.policy.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
