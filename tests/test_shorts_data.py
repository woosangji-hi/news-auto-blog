"""쇼츠 시세 규칙 시험 (인터넷 사용 안 함)"""
import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import shorts_data as d  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
