"""Word recognition for a bedtime the user asks for."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bedtime_words import changed_time, is_cancel, is_no, is_yes, parse_bedtime  # noqa: E402

EVENING = datetime(2026, 12, 6, 21, 0, 0)
MIDNIGHT = datetime(2026, 12, 6, 0, 30, 0)


def at(text: str, now: datetime = EVENING) -> str:
    parsed = parse_bedtime(text, now)
    return parsed.strftime("%m-%d %H:%M") if parsed else ""


class BedtimeParsingTests(unittest.TestCase):
    def test_bare_clock_time_in_sleep_talk_is_a_night_time(self) -> None:
        # Said in the evening, "12点睡" is tonight's midnight, not tomorrow noon.
        self.assertEqual(at("我12点睡"), "12-07 00:00")
        self.assertEqual(at("今晚十二点睡，到点帮我停抖音"), "12-07 00:00")
        self.assertEqual(at("两点睡"), "12-07 02:00")
        self.assertEqual(at("我5点睡"), "12-07 05:00")

    def test_chinese_numerals_and_minutes(self) -> None:
        self.assertEqual(at("十二点半睡"), "12-07 00:30")
        # A bare 11 is ambiguous in sleep talk and stays where it is said;
        # the lead word makes it an evening time.
        self.assertEqual(at("晚上十一点三刻睡"), "12-06 23:45")
        self.assertEqual(at("睡觉时间 0点"), "12-07 00:00")
        # 12 a.m. written in clock form, said in sleep talk.
        self.assertEqual(at("0:30睡"), "12-07 00:30")

    def test_explicit_lead_word_wins(self) -> None:
        self.assertEqual(at("晚上11点半睡"), "12-06 23:30")
        self.assertEqual(at("晚上12点睡"), "12-07 00:00")
        self.assertEqual(at("今晚十一点半"), "12-06 23:30")
        self.assertEqual(at("半夜一点"), "12-07 01:00")
        self.assertEqual(at("夜里两点睡"), "12-07 02:00")
        self.assertEqual(at("凌晨1点睡"), "12-07 01:00")
        self.assertEqual(at("凌晨12点睡"), "12-07 00:00")
        self.assertEqual(at("中午12点吃饭"), "12-07 12:00")

    def test_clock_with_colon(self) -> None:
        self.assertEqual(at("23:30睡"), "12-06 23:30")
        # Said at 21:00, 19:05 has passed: a bare "7:05" means the next morning.
        self.assertEqual(at("我 7:05 睡"), "12-07 07:05")

    def test_a_bare_evening_hour_in_sleep_talk_is_left_alone(self) -> None:
        # "7点睡" is ambiguous at 21:00, so it is not moved into the evening.
        self.assertEqual(at("我7点睡"), "12-07 07:00")
        self.assertEqual(at("我11点睡"), "12-07 11:00")
        # With the lead word there is no ambiguity.
        self.assertEqual(at("晚上11点睡"), "12-06 23:00")

    def test_past_midnight_the_small_hours_are_still_ahead(self) -> None:
        self.assertEqual(at("两点睡", MIDNIGHT), "12-06 02:00")
        self.assertEqual(at("凌晨1点睡", MIDNIGHT), "12-06 01:00")
        # But 12 a.m. itself has just passed: it means the coming midnight.
        self.assertEqual(at("我12点睡", MIDNIGHT), "12-07 00:00")

    def test_a_time_that_passed_means_the_next_day(self) -> None:
        self.assertEqual(at("23:30睡", datetime(2026, 12, 6, 23, 45)), "12-07 23:30")

    def test_text_without_a_clock_time_is_not_an_agreement(self) -> None:
        for text in ("今晚早点睡", "睡个好觉", "帮我暂停抖音", "", "我有12个app", "中午一起吃饭"):
            with self.subTest(text=text):
                self.assertIsNone(parse_bedtime(text, EVENING))

    def test_out_of_range_times_are_ignored(self) -> None:
        self.assertIsNone(parse_bedtime("25点睡", EVENING))
        self.assertIsNone(parse_bedtime("12点61分睡", EVENING))


class BedtimeReplyTests(unittest.TestCase):
    def test_only_a_bare_affirmative_is_a_yes(self) -> None:
        for message in ("好", "好的。", "行吧", "OK", "可以！", "嗯嗯", "同意", "暂停吧"):
            with self.subTest(message=message):
                self.assertTrue(is_yes(message), message)
                self.assertFalse(is_no(message), message)

    def test_ordinary_chat_is_never_a_yes(self) -> None:
        # A "yes" only counts while a question waits, and even then only alone.
        for message in ("好耶今晚看球", "好的我去洗澡了", "可以给我讲个故事吗", "嗯今天挺累的", "", "好，不过等一下"):
            with self.subTest(message=message):
                self.assertFalse(is_yes(message), message)

    def test_refusals(self) -> None:
        for message in ("不用了", "算了", "等等", "先不停", "不要", "晚点再说", "取消"):
            with self.subTest(message=message):
                self.assertTrue(is_no(message), message)
                self.assertFalse(is_yes(message), message)

    def test_cancel_and_change_are_distinct(self) -> None:
        for message in ("今晚不用了", "取消约定", "不用提醒我了"):
            with self.subTest(message=message):
                self.assertTrue(is_cancel(message), message)
        self.assertEqual(changed_time("改成12点半", EVENING), datetime(2026, 12, 7, 0, 30))
        self.assertEqual(changed_time("推迟到一点", EVENING), datetime(2026, 12, 7, 1, 0))
        # A bare time is not a change, and neither is an unrelated sentence.
        self.assertIsNone(changed_time("12点半", EVENING))
        self.assertIsNone(changed_time("改天再说", EVENING))


if __name__ == "__main__":
    unittest.main()
