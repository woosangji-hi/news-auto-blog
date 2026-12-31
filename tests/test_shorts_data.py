"""쇼츠 시세 규칙 시험 (인터넷 사용 안 함)"""
import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import shorts_data as d  # noqa: E402
import shorts_script as sc  # noqa: E402
from common import KST, load_yaml  # noqa: E402

SLOTS = load_yaml(ROOT / "config" / "shorts.yaml")["slots"]
NOW = dt.datetime(2026, 12, 31, 21, 45, tzinfo=KST)


def q(name, group, time="21:44", date="2026-12-31"):
    return {"name": name, "group": group, "time": time, "date": date}


class Futures(unittest.TestCase):
    def test_frozen_futures_dropped_stock_kept(self):
        got = d.drop_old_index([q("나스닥 선물", "index", "21:04"), q("다우 선물", "index"), q("엔비디아", "stock", "05:00")], NOW)
        self.assertEqual([x["name"] for x in got], ["다우 선물", "엔비디아"])

    def test_enough(self):
        three = [q(n, "stock") for n in "abc"]
        self.assertTrue(d.enough(three, SLOTS["us_pre"]))
        self.assertFalse(d.enough(three[:2], SLOTS["us_pre"]))
        self.assertFalse(d.enough(three, SLOTS["us_close"]))        # 마감 회차는 지수가 꼭 있어야 한다
        self.assertTrue(d.enough([q("a", "index"), q("b", "index")], SLOTS["us_close"]))


class Rounding(unittest.TestCase):
    def test_spoken_value_is_allowed(self):
        """12/31 엔비디아 -1.15%: 화면은 -1.2% 인데 검사가 1.2 를 막아 주인공이 바뀌었다"""
        data = {"quotes": [{"key": "q1", "name": "엔비디아", "group": "stock", "unit": "", "last": 135.1, "prev": 136.67, "change": -1.57,
                            "change_pct": -1.15, "last_text": "135.10", "change_text": "-1.57", "history": []}],
                "headlines": [], "events": [], "fetched_at": NOW.isoformat()}
        self.assertIn("1.2", sc.allowed_numbers(data))
        self.assertNotIn("1.3", sc.allowed_numbers(data))


if __name__ == "__main__":
    unittest.main()
