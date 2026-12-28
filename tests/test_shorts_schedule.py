"""쇼츠 예약 시험:  python -m unittest discover -s tests -v   (인터넷·API 사용 안 함)"""
import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import shorts_pipeline as p  # noqa: E402
import shorts_schedule as s  # noqa: E402
from common import KST, load_yaml  # noqa: E402

CFG = load_yaml(ROOT / "config" / "shorts.yaml")
t = lambda x: dt.datetime.fromisoformat(x).replace(tzinfo=KST)  # noqa: E731


class Next(unittest.TestCase):
    def test_midnight_start_does_not_wait_a_day_for_missed_premarket(self):
        """12/23 자정 넘어 시작한 실행: 놓친 22:00 편이 아니라 아침 08:00 편을 골라야 한다"""
        self.assertEqual(s.next_slot(CFG, t("2026-12-24T00:11")), (t("2026-12-24T08:00"), "us_close"))

    def test_catches_up_within_limit(self):
        self.assertEqual(s.next_slot(CFG, t("2026-12-28T16:40"))[1], "kr_close")
        self.assertEqual(s.next_slot(CFG, t("2026-12-28T22:20"))[1], "us_pre")
        self.assertEqual(s.next_slot(CFG, t("2026-12-28T22:31"))[1], "us_close")

    def test_after_moves_on(self):
        self.assertEqual(s.next_slot(CFG, t("2026-12-28T15:43"), t("2026-12-28T16:00")), (t("2026-12-28T22:00"), "us_pre"))

    def test_chain_covers_every_slot_for_four_weeks(self):
        now, after, got = t("2026-12-28T00:00"), None, []
        while now < t("2027-01-25T00:00"):
            post, name = s.next_slot(CFG, now, after)
            got.append((post, name))
            now = max(now, post - dt.timedelta(minutes=20))
            after = post
        want = [x for x in s.occurrences(CFG["slots"], dt.date(2026, 12, 28), 28)]
        self.assertEqual(got[: len(want)], want)

    def test_last_due(self):
        self.assertEqual(s.last_due(CFG, t("2026-12-28T16:46")), (t("2026-12-28T16:00"), "kr_close"))
        self.assertEqual(s.last_due(CFG, t("2026-12-28T16:44"))[1], "week_ahead")


class Fresh(unittest.TestCase):
    def test_late(self):
        pre, kr = CFG["slots"]["us_pre"], CFG["slots"]["kr_close"]
        self.assertTrue(p.too_late(pre, CFG, t("2026-12-28T22:00"), t("2026-12-28T22:30")))
        self.assertFalse(p.too_late(pre, CFG, t("2026-12-28T22:00"), t("2026-12-28T22:10")))
        self.assertFalse(p.too_late(kr, CFG, t("2026-12-28T16:00"), t("2026-12-28T17:00")))
        self.assertTrue(p.too_late(kr, CFG, t("2026-12-28T16:00"), t("2026-12-28T18:01")))

    def test_stale_only_for_live(self):
        pre, kr = CFG["slots"]["us_pre"], CFG["slots"]["kr_close"]
        old = t("2026-12-28T21:00").isoformat()
        self.assertTrue(p.stale(pre, CFG, old, t("2026-12-28T22:00")))
        self.assertFalse(p.stale(kr, CFG, old, t("2026-12-28T22:00")))


if __name__ == "__main__":
    unittest.main()
