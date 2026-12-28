"""쇼츠 공통 요소 시험: 엔딩·설명란·태그·댓글 (인터넷·API 사용 안 함)"""
import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import shorts_after as after  # noqa: E402
import shorts_extras as e  # noqa: E402
import shorts_upload as up  # noqa: E402
from common import KST, load_yaml  # noqa: E402

CFG = load_yaml(ROOT / "config" / "shorts.yaml")
t = lambda x: dt.datetime.fromisoformat(x).replace(tzinfo=KST)  # noqa: E731
Q = {"key": "q1", "name": "현대차", "group": "stock", "unit": "", "change_pct": -4.84, "change": -1, "date": "2026-12-28"}
DATA = {"slot": "kr_close", "data_mode": "daily", "fetched_at": t("2026-12-28T15:52").isoformat(), "quotes": [Q]}
SCRIPT = {"title": "제목", "hook": {"key": "q1"}, "hashtags": ["코스피", "관세", "자동차"], "description": "현대차 주가는 내렸습니다."}


class Ending(unittest.TestCase):
    def test_skips_holidays(self):
        """1/1(금)은 한국·미국 모두 휴장 → 토요일 용어 편을 예고해야 한다"""
        self.assertEqual(e.next_episode(CFG, "us_close", t("2027-01-01T07:46"))[1], "explain")
        self.assertIn("내일", e.ending(CFG, "us_close", t("2027-01-01T07:46"))["narration"])

    def test_every_time_has_words(self):
        for s in CFG["slots"].values():
            self.assertIn(s["post_at"], CFG["ending"]["spoken_time"])


class Search(unittest.TestCase):
    def test_line_and_tags(self):
        line, tags = e.search_text(DATA, SCRIPT, CFG)
        self.assertEqual(line, "현대차 주가 -4.8%, 오늘 증시 시황 12/28")
        self.assertIn("현대차 주가", tags)
        self.assertLessEqual(len(tags), 15)
        h = e.hashtags(DATA, SCRIPT, CFG)
        self.assertTrue(3 <= len(h) <= 5)
        cap = up.caption({**SCRIPT, "seo_line": line, "hashtags": h}, CFG)
        self.assertTrue(cap.startswith("현대차 주가 -4.8%"))
        self.assertIn(CFG["disclaimer"], cap)


class Comment(unittest.TestCase):
    def test_trading_day_word(self):
        self.assertEqual(e.next_krx_day(t("2026-12-28T07:45")), "오늘")
        self.assertEqual(e.next_krx_day(t("2026-12-28T15:52")), "내일")
        self.assertEqual(e.next_krx_day(t("2026-12-30T15:52")), "월요일")     # 12/31·1/1 휴장, 주말

    def test_no_banned_or_leftover(self):
        for slot in CFG["slots"]:
            for i in range(6):
                d = {**DATA, "slot": slot, "fetched_at": t(f"2026-12-{20 + i}T10:00").isoformat()}
                c = e.comment(d, SCRIPT, CFG)
                self.assertNotIn("{", c)
                self.assertFalse(any(b in c for b in CFG["banned_phrases"]))

    def test_retry_stops_on_success(self):
        n = []

        def fn():
            n.append(1)
            if len(n) < 3:
                raise RuntimeError("404")
        with mock.patch.object(after.time, "sleep"):
            self.assertTrue(after.retry("x", fn))
        self.assertEqual(len(n), 3)


if __name__ == "__main__":
    unittest.main()
