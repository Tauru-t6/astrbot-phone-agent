"""A bedtime the user asks for: ask at that time, suspend only on consent.

Extracted from main.py so the plugin file keeps only assembly. This is a mixin:
every method assumes the plugin supplies config, audit, the device helpers and
the chat-message sender, so it must be mixed into PhoneAgentPlugin.

How one agreement runs:

  set        the user says when they will sleep (``phone_bedtime`` tool)
  ask        at that time the bot asks and waits a short while for an answer
  yes ->     the video apps are suspended until the user asks for release
  no/quiet   nothing is touched

Nothing here suspends an app without that explicit answer, and a reply only
counts while a question is actually waiting.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from astrbot.api import logger

try:
    from .device_app import plugin_data_path
    from .storage import write_json_atomic
    from .bedtime_words import changed_time, clock_label, is_cancel, is_no, is_yes, parse_bedtime
except ImportError:  # pragma: no cover - direct-module test harness
    from device_app import plugin_data_path
    from storage import write_json_atomic
    from bedtime_words import changed_time, clock_label, is_cancel, is_no, is_yes, parse_bedtime

# How long the bot waits for the user's answer once it has asked.
ASK_WINDOW_SECONDS = 600

STATUS_SCHEDULED = "scheduled"   # waiting for the agreed time
STATUS_ASKING = "asking"         # the question was sent; waiting for an answer
STATUS_APPLYING = "applying"     # the user agreed and app policies are being applied
STATUS_ENFORCED = "enforced"     # apps are suspended until the user asks
ACTIVE = {STATUS_SCHEDULED, STATUS_ASKING, STATUS_APPLYING, STATUS_ENFORCED}

# A model passes the time as HH:MM. Everything else is left to the word parser.
_CLOCK_TIME = re.compile(r"^\s*([01]?\d|2[0-3])[:：]([0-5]\d)\s*$")
_LEASE_SOURCE = "bedtime"


def _lease_source(user_id: str) -> str:
    digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:24]
    return f"bedtime-{digest}"


def _text(value: Any, limit: int = 240) -> str:
    """Same shape as main's helper: collapse whitespace, then truncate."""
    return " ".join(str(value or "").split())[:limit]


class BedtimeMixin:
    """One bedtime agreement per user, suspended only after an explicit yes."""

    # ---------- storage

    def _bedtime_path(self) -> str:
        return str(plugin_data_path(self.config.get("bedtime_state_path"), "phone_agent_bedtime.json"))

    def _bedtime_save(self) -> None:
        write_json_atomic(self._bedtime_path(), {"version": 1, "agreements": self._bedtime})

    def _bedtime_load(self) -> None:
        self._bedtime_terminate()
        self._bedtime: dict[str, dict[str, Any]] = {}
        self._bedtime_tasks: dict[str, asyncio.Task] = {}
        self._bedtime_locks: dict[str, asyncio.Lock] = {}
        try:
            path = Path(self._bedtime_path())
            if not path.exists():
                return
            values = json.loads(path.read_text(encoding="utf-8"))
            agreements = values.get("agreements") if isinstance(values, dict) else None
            if not isinstance(agreements, dict):
                return
            now = time.time()
            for user_id, raw in agreements.items():
                if not isinstance(raw, dict) or not self._finite_json(raw):
                    continue
                agreement = dict(raw)
                status = agreement.get("status")
                if not isinstance(status, str) or status not in ACTIVE or not isinstance(agreement.get("session"), str):
                    continue
                due = agreement.get("due")
                packages = agreement.get("packages", [])
                if (type(due) not in (int, float) or not math.isfinite(due) or not isinstance(packages, list)
                        or any(not isinstance(package, str) for package in packages)):
                    continue
                source = agreement.get("lease_source", _LEASE_SOURCE)
                if source not in (_LEASE_SOURCE, _lease_source(user_id)):
                    continue
                if packages and status != STATUS_ENFORCED:
                    # Older versions could replace a live suspension with a
                    # scheduled question, carrying the still-owned packages.
                    packages = [pkg for pkg in packages if source in self._policy_leases.get(pkg, {})]
                if packages:
                    agreement.update(status=STATUS_ENFORCED, packages=packages, lease_source=source)
                elif status == STATUS_ASKING:
                    asked = agreement.get("asked_at")
                    if type(asked) not in (int, float) or not 0 <= now - asked < ASK_WINDOW_SECONDS:
                        continue
                elif status != STATUS_SCHEDULED or now - due >= ASK_WINDOW_SECONDS:
                    continue
                self._bedtime[user_id] = agreement
        except (OSError, ValueError, TypeError, RuntimeError):
            logger.warning("phone agent bedtime file is invalid; ignoring it")

    def _bedtime_start_loaded(self) -> None:
        for user_id, agreement in self._bedtime.items():
            if agreement["status"] == STATUS_SCHEDULED:
                self._bedtime_schedule(user_id)
            elif agreement["status"] == STATUS_ASKING:
                self._bedtime_tasks[user_id] = asyncio.create_task(self._bedtime_wait_answer(user_id, agreement))

    def _bedtime_schedule(self, user_id: str) -> None:
        old = self._bedtime_tasks.pop(user_id, None)
        if old and old is not asyncio.current_task() and not old.done():
            old.cancel()
        self._bedtime_tasks[user_id] = asyncio.create_task(self._bedtime_run(user_id))

    def _bedtime_stop(self, user_id: str) -> None:
        task = self._bedtime_tasks.pop(user_id, None)
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()

    def _bedtime_terminate(self) -> None:
        for user_id in list(getattr(self, "_bedtime_tasks", {})):
            self._bedtime_stop(user_id)

    # ---------- helpers

    def _bedtime_session(self, user_id: str) -> str:
        """The private chat a user was last seen in, if the plugin remembers one."""
        getter = getattr(self, "_night_guard_session", None)
        return _text(getter(user_id), 240) if callable(getter) else ""

    def _bedtime_packages(self) -> list[str]:
        return sorted(self._night_guard_packages())

    def _bedtime_public(self, user_id: str) -> dict[str, Any]:
        agreement = self._bedtime.get(user_id)
        if not agreement or agreement.get("status") not in ACTIVE:
            return {}
        return {"status": agreement["status"], "due": agreement.get("due"),
                "asked_at": agreement.get("asked_at"), "packages": agreement.get("packages") or []}

    # ---------- the user's words

    def _bedtime_when(self, time_text: str, message: str) -> datetime | None:
        """The agreed time: the model's ``HH:MM`` first, the user's words second."""
        # The model is told to pass HH:MM, but a bare hour can arrive as a number.
        match = _CLOCK_TIME.match(_text(time_text, 40))
        now = datetime.now()
        if match:
            target = now.replace(hour=int(match.group(1)), minute=int(match.group(2)), second=0, microsecond=0)
            # A time that just passed means the next day, as with any clock.
            if target <= now:
                target += timedelta(days=1)
            return target
        return parse_bedtime(message or time_text, now)

    def _bedtime_set(self, user_id: str, session: str, when: datetime) -> dict[str, Any]:
        previous = self._bedtime.get(user_id) or {}
        if previous.get("status") in {STATUS_ENFORCED, STATUS_APPLYING}:
            return {"success": False, "error": "先解除当前暂停，再设置新的睡前约定。"}
        agreement = {
            "status": STATUS_SCHEDULED, "due": when.timestamp(), "session": session,
            "packages": [],
            "set_at": time.time(),
        }
        try:
            write_json_atomic(self._bedtime_path(), {"version": 1, "agreements": {**self._bedtime, user_id: agreement}})
        except (ValueError, OSError):
            return {"success": False, "error": "无法保存睡前约定，请检查存储空间。"}
        self._bedtime[user_id] = agreement
        self._bedtime_schedule(user_id)
        self._audit("bedtime_set", user_id=user_id, due=agreement["due"])
        label = "今天" if when.date() == datetime.now().date() else "明天"
        return {"success": True, "due": agreement["due"],
                "message": f"好，{label} {clock_label(when)} 我会先问你，你说可以我再暂停应用；中途说「今晚不用了」可以取消。"}

    def _bedtime_cancel(self, user_id: str) -> dict[str, Any]:
        agreement = self._bedtime.get(user_id)
        if not agreement or agreement.get("status") not in {STATUS_SCHEDULED, STATUS_ASKING}:
            return {"success": False, "error": "现在没有待执行的睡前约定"}
        self._bedtime_finish(user_id)
        self._audit("bedtime_cancelled", user_id=user_id)
        return {"success": True, "message": "好，今晚我不问了，早点睡。"}

    # ---------- the agreed time

    async def _bedtime_run(self, user_id: str) -> None:
        """Wait for the agreed time, then ask. Suspends only on an explicit yes."""
        try:
            while True:
                agreement = self._bedtime.get(user_id)
                if not agreement or agreement.get("status") != STATUS_SCHEDULED:
                    return
                await asyncio.sleep(max(0.0, float(agreement["due"]) - time.time()))
                if self._bedtime.get(user_id) is not agreement or self._terminating:
                    return
                if time.time() - agreement["due"] >= ASK_WINDOW_SECONDS:
                    self._bedtime_finish(user_id)
                    return
                if not self._enabled() or not self._feature("policy_tools"):
                    await asyncio.sleep(60)
                    continue
                sent = await self._bedtime_ask(user_id)
                if sent or self._bedtime.get(user_id) is not agreement:
                    return
                # The question could not be delivered. Try again shortly.
                await asyncio.sleep(60)
        except asyncio.CancelledError:
            return

    async def _bedtime_ask(self, user_id: str) -> bool:
        agreement = self._bedtime.get(user_id)
        if not agreement or agreement.get("status") != STATUS_SCHEDULED:
            return False
        session = agreement.get("session") or ""
        if ":FriendMessage:" not in session:
            self._bedtime_finish(user_id)
            self._audit("bedtime_failed", user_id=user_id, reason="no_private_session")
            return False
        if user_id not in self._allowed_users():
            self._bedtime_finish(user_id)
            self._audit("bedtime_failed", user_id=user_id, reason="not_authorized")
            return False
        ok, error = await self._send_proactive_message(
            session, "到你说的睡觉时间了，现在暂停视频应用吗？回「好」我就暂停，回「不用」就不管你。", timeout=30)
        if self._bedtime.get(user_id) is not agreement or self._terminating:
            return False
        if not ok:
            self._audit("bedtime_ask_failed", user_id=user_id, error_type=error)
            return False
        agreement["status"] = STATUS_ASKING
        agreement["asked_at"] = time.time()
        self._bedtime_save()
        self._audit("bedtime_asked", user_id=user_id)
        self._bedtime_stop(user_id)
        self._bedtime_tasks[user_id] = asyncio.create_task(self._bedtime_wait_answer(user_id, agreement))
        return True

    async def _bedtime_wait_answer(self, user_id: str, expected_agreement=None) -> None:
        """No answer within the window means no: the phone is left alone."""
        agreement = expected_agreement or self._bedtime.get(user_id)
        if agreement is None:
            return
        try:
            await asyncio.sleep(max(0, agreement["asked_at"] + ASK_WINDOW_SECONDS - time.time()))
        except asyncio.CancelledError:
            return
        if self._bedtime.get(user_id) is agreement and agreement.get("status") == STATUS_ASKING:
            self._bedtime_finish(user_id)
            self._audit("bedtime_no_answer", user_id=user_id)

    async def _bedtime_answer(self, user_id: str, message: str) -> str | None:
        lock = self._bedtime_locks.setdefault(user_id, asyncio.Lock())
        async with lock:
            return await self._bedtime_answer_locked(user_id, message)

    async def _bedtime_answer_locked(self, user_id: str, message: str) -> str | None:
        """The user's reply to a waiting bedtime question, or None if it is not one."""
        agreement = self._bedtime.get(user_id)
        if not agreement or agreement.get("status") != STATUS_ASKING:
            return None
        asked = agreement.get("asked_at")
        if (type(asked) not in (float, int) or not 0 <= time.time() - asked < ASK_WINDOW_SECONDS
                or self._terminating or not self._enabled() or not self._feature("policy_tools")
                or user_id not in self._allowed_users()):
            self._bedtime_finish(user_id)
            return None
        if is_no(message) or is_cancel(message):
            self._bedtime_finish(user_id)
            self._audit("bedtime_declined", user_id=user_id)
            return "好，那我不暂停。需要的时候再跟我说。"
        if not is_yes(message):
            return None
        packages = self._bedtime_packages()
        if not packages:
            self._bedtime_finish(user_id)
            return "想暂停，但夜间守护的应用列表是空的，先在插件配置里加上要暂停的应用。"
        source = _lease_source(user_id)
        applying = dict(agreement, status=STATUS_APPLYING, packages=packages, lease_source=source)
        try:
            write_json_atomic(self._bedtime_path(), {"version": 1, "agreements": {**self._bedtime, user_id: applying}})
        except (ValueError, OSError):
            return "无法保存暂停记录，本次未执行。"
        self._bedtime_stop(user_id)
        self._bedtime[user_id] = agreement = applying
        # The night guard's dry-run switch does not apply here: the user has
        # just answered this very question with a yes.
        suspended: list[str] = []
        failed: list[str] = []
        try:
            for package in packages:
                if (self._terminating or not self._enabled() or not self._feature("policy_tools")
                        or user_id not in self._allowed_users() or package not in self._night_guard_packages()):
                    failed.append(package)
                    continue
                result = await self._execute_app_policy(package, "disable", source=source)
                if result.get("success"):
                    suspended.append(package)
                else:
                    failed.append(package)
                self._audit("bedtime_suspend", user_id=user_id, package=package,
                            success=bool(result.get("success")), error_code=_text(result.get("error_code"), 80))
        finally:
            # A cancelled request may have reached the phone. Preserve any
            # lease already recorded by the policy engine, without replaying it.
            held = [pkg for pkg in packages if pkg in suspended or source in self._policy_leases.get(pkg, {})]
            if held:
                agreement.update(status=STATUS_ENFORCED, packages=held, asked_at=None, enforced_at=time.time())
                self._bedtime_save()
            else:
                self._bedtime_finish(user_id)
        if not suspended:
            return "暂停结果待确认，可说「解除限制」尝试恢复。" if held else "暂停没有成功，手机可能没连上或者 Shizuku 没启动。"
        note = "" if not failed else f"（{len(failed)} 个应用没能暂停）"
        return f"已暂停 {len(suspended)} 个视频应用{note}。醒了跟我说「解除限制」就恢复，晚安。"

    def _bedtime_finish(self, user_id: str) -> None:
        self._bedtime.pop(user_id, None)
        self._bedtime_save()
        self._bedtime_stop(user_id)

    # ---------- release and the chat entry point

    def _bedtime_remove_restored(self, restored: list[str]) -> None:
        changed = False
        for user_id, agreement in list(self._bedtime.items()):
            if agreement.get("status") != STATUS_ENFORCED:
                continue
            source = agreement.get("lease_source", _LEASE_SOURCE)
            remaining = [pkg for pkg in agreement["packages"]
                         if pkg not in restored or source in self._policy_leases.get(pkg, {})]
            if remaining == agreement["packages"]:
                continue
            changed = True
            if remaining:
                agreement["packages"] = remaining
            else:
                del self._bedtime[user_id]
        if changed:
            self._bedtime_save()

    async def _bedtime_release(self, user_id: str) -> dict[str, Any]:
        lock = self._bedtime_locks.setdefault(user_id, asyncio.Lock())
        async with lock:
            return await self._bedtime_release_locked(user_id)

    async def _bedtime_release_locked(self, user_id: str) -> dict[str, Any]:
        """Restore the apps a bedtime agreement suspended. Nothing else."""
        agreement = self._bedtime.get(user_id)
        if not agreement or agreement.get("status") != STATUS_ENFORCED or not agreement.get("packages"):
            return {"success": False, "error": "没有睡前约定暂停的应用"}
        source = agreement.get("lease_source") or _LEASE_SOURCE
        restored, pending, still_held = [], [], []
        for package in agreement["packages"]:
            if source == _LEASE_SOURCE and any(
                uid != user_id and other.get("lease_source", _LEASE_SOURCE) == source
                and package in other.get("packages", []) for uid, other in self._bedtime.items()
            ):
                still_held.append(package)
                continue
            result = await self._execute_app_policy(package, "enable", source=source)
            if not result.get("success"):
                pending.append(package)
            elif result.get("still_suspended"):
                still_held.append(package)
            else:
                restored.append(package)
            self._audit("bedtime_restore", user_id=user_id, package=package,
                        success=bool(result.get("success")), error=_text(result.get("error"), 180))
        if pending:
            # Keep the record so a later "解除限制" can retry what is still held.
            agreement["packages"] = pending
            self._bedtime_save()
            return {"success": False, "error": f"有 {len(pending)} 个应用没能恢复，手机连上后再说一次「解除限制」。"}
        self._bedtime_finish(user_id)
        return {"success": True, "restored": restored, "still_held": still_held}

    async def _bedtime_on_message(self, user_id: str, message: str) -> str | None:
        """React to a private message that concerns a bedtime agreement.

        Returns the reply to send, or None when the message is not about one.
        """
        agreement = self._bedtime.get(user_id)
        if not agreement:
            return None
        if agreement.get("status") == STATUS_ASKING:
            return await self._bedtime_answer(user_id, message)
        if agreement.get("status") == STATUS_ENFORCED:
            return None
        if agreement.get("status") == STATUS_APPLYING:
            return None
        # Waiting for the agreed time: it can still be cancelled or moved.
        if is_cancel(message):
            return self._bedtime_cancel(user_id)["message"]
        when = changed_time(message)
        if when is None:
            return None
        moved = self._bedtime_set(user_id, agreement.get("session") or self._bedtime_session(user_id), when)
        return moved.get("message") or moved.get("error")
