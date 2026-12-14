"""Word recognition for a bedtime the user asks for.

Pure functions only: no state, no I/O. The agreement itself lives in
``bedtime.py``.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
_MINUTE_WORDS = {"": 0, "整": 0, "半": 30, "一刻": 15, "三刻": 45}

_HOUR_TOKEN = r"(?:[01]?\d|2[0-3]|[一二两三四五六七八九十]{1,3})"
_CLOCK = re.compile(
    r"(?<![\d:])(" + _HOUR_TOKEN + r")\s*(?:[:：]\s*(\d{1,2})|(?:点|时)(?:钟)?\s*(\d{1,2}分?|整|半|一刻|三刻)?)"
)
# A time of day in front of the clock: "晚上11点" is 23:00, "凌晨1点" is 01:00.
_LEAD = re.compile(r"(晚上|夜里|今晚|半夜|下午|中午|凌晨|清晨|早上|早晨|上午)\s*$")
_CHANGE_PREFIX = ("改成", "改到", "推迟到", "提前到", "推迟", "提前", "换到", "改")
_CANCEL_PREFIX = ("今晚不用", "今晚不睡", "不用提醒", "别提醒", "取消约定", "取消睡前", "不睡了",
                  "算了", "取消", "不用了")
_NO_PREFIX = ("不用", "不要", "不了", "算了", "取消", "先不", "等等", "等下", "晚点", "还不想", "别停", "no")
_YES_EXACT = {"好", "好的", "好呀", "好啊", "好吧", "好嘞", "行", "行的", "行吧", "可以", "可以吧", "嗯", "嗯嗯",
              "同意", "暂停吧", "停吧", "来吧", "是", "是的", "ok", "okay", "yes", "y"}


def _text(value: Any, limit: int = 240) -> str:
    """Same shape as main's helper: collapse whitespace, then truncate."""
    return " ".join(str(value or "").split())[:limit]


def _bare(message: str) -> str:
    """A message reduced for matching: trimmed, no trailing punctuation, lower-case."""
    return _text(message, 200).strip().strip("。.!！?？~～,，、 ").lower()


def _cn_int(token: str) -> int | None:
    """0–99 written with Chinese numerals, or None when it is not one."""
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if len(token) == 1:
        return _CN_DIGITS.get(token)
    if token[0] == "十":
        return 10 + _CN_DIGITS[token[1]] if token[1] in _CN_DIGITS else None
    if len(token) == 2 and token[1] == "十":
        return _CN_DIGITS[token[0]] * 10 if token[0] in _CN_DIGITS else None
    if len(token) == 3 and token[1] == "十":
        if token[0] in _CN_DIGITS and token[2] in _CN_DIGITS:
            return _CN_DIGITS[token[0]] * 10 + _CN_DIGITS[token[2]]
    return None


def parse_bedtime(text: str, now: datetime | None = None) -> datetime | None:
    """The next occurrence of a clock time in ``text``, or None.

    Understands ``12点``, ``十二点半``, ``23:30``, ``晚上11点半`` and ``凌晨1点``.
    A time that already passed today means the next day: nobody schedules sleep
    for the past, and a small-hours time belongs to the coming night.
    """
    now = now or datetime.now()
    raw = _text(text, 300)
    # Talk about sleeping puts a bare clock time in the night: said at 21:00,
    # "12点睡" is tonight's midnight and "十一点睡" is 23:00.
    night_talk = any(word in raw for word in ("睡", "就寝", "上床"))
    found: list[tuple[int, int]] = []
    for match in _CLOCK.finditer(raw):
        hour = _cn_int(match.group(1))
        minute_token = _text(match.group(2) or match.group(3) or "", 4).rstrip("分")
        if minute_token in _MINUTE_WORDS:
            minute = _MINUTE_WORDS[minute_token]
        elif minute_token.isdigit():
            minute = int(minute_token)
        else:
            # A written minute that makes no sense invalidates the whole time,
            # instead of being read as "no minute given".
            found = []
            break
        if hour is None or hour > 23 or minute > 59:
            found = []
            break
        lead = _LEAD.search(raw[:match.start()])
        if lead:
            word = lead.group(1)
            if word in {"晚上", "夜里", "今晚", "半夜", "凌晨"} and hour == 12:
                hour = 0
            elif word == "下午" and 0 < hour < 12:
                hour += 12
            elif word == "中午" and 0 < hour < 6:
                hour += 12
            elif word in {"晚上", "今晚", "夜里", "半夜"} and 6 <= hour < 12:
                hour += 12
        elif night_talk and hour == 12:
            # A bare "12点睡" is tonight's midnight. The other hours are left
            # alone: "7点睡" is ambiguous (this evening or tomorrow morning?),
            # and "晚上7点睡" says it plainly when the evening is meant.
            hour = 0
        found.append((hour, minute))
    if not found:
        return None
    hour, minute = found[-1]
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


def is_yes(message: str) -> bool:
    """Only meaningful while a bedtime question is waiting for an answer."""
    return _bare(message) in _YES_EXACT


def is_no(message: str) -> bool:
    bare = _bare(message)
    return bool(bare) and bare.startswith(_NO_PREFIX)


def is_cancel(message: str) -> bool:
    bare = _bare(message)
    return bool(bare) and bare.startswith(_CANCEL_PREFIX)


def changed_time(message: str, now: datetime | None = None) -> datetime | None:
    """The new time when ``message`` moves an agreement, or None.

    A plain time is not a change: the message has to start with a change word
    and then name a time, as in ``改成12点半``.
    """
    bare = _bare(message)
    if not bare or not bare.startswith(_CHANGE_PREFIX):
        return None
    # A change to a bedtime is sleep talk even when the word is not repeated.
    return parse_bedtime(bare + " 睡", now)


def clock_label(target: datetime) -> str:
    return target.strftime("%H:%M")
