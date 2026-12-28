"""성과 기록·리포트·역산 시험 (인터넷·텔레그램 사용 안 함)"""
import datetime as dt, json, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import stats  # noqa: E402

AM = dt.datetime(2026, 12, 29, 8, 30, tzinfo=stats.KST)
PM = dt.datetime(2026, 12, 29, 21, 0, tzinfo=stats.KST)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(stats, "DIR", Path(self.tmp.name))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()


class Parse(Base):
    def test_daily(self):
        r = stats.parse_line("방문 1,235 전체 645명, 이웃: 28", AM)
        self.assertEqual((r["date"], r["visitors"], r["total"], r["neighbors"]), ("2026-12-28", 1235, 645, 28))
        self.assertEqual(stats.parse_line("방문자수 35", PM)["date"], "2026-12-29")
        self.assertEqual(stats.parse_line("12/27 방문 20", PM)["date"], "2026-12-27")
        self.assertEqual(stats.parse_line("12월 31일 방문 20", dt.datetime(2027, 1, 2, 9, tzinfo=stats.KST))["date"], "2026-12-31")

    def test_post_and_chatter(self):
        r = stats.parse_line("청약통장 조회 45 공감 3 댓글 1", AM)
        self.assertEqual((r["kind"], r["title"], r["views"], r["likes"], r["comments"]), ("post", "청약통장", 45, 3, 1))
        for s in ("고마워", "내일 글 3개 올릴게", "13/45 방문 3"):
            self.assertIsNone(stats.parse_line(s, AM), s)

    def test_record_updates_same_day(self):
        stats.record("방문 10 이웃 28", AM)
        stats.record("방문 12", AM)
        rows = stats._read("daily.csv", stats.DAILY_COLS)
        self.assertEqual([(r["date"], r["visitors"], r["neighbors"]) for r in rows], [("2026-12-28", "12", "28")])


class Telegram(Base):
    def test_only_owner_chat(self):
        ts = int(AM.timestamp())
        ups = {"result": [{"update_id": 5, "message": {"chat": {"id": 999}, "date": ts, "text": "방문 9999"}},
                          {"update_id": 6, "message": {"chat": {"id": 1}, "date": ts, "text": "방문 35 이웃 29"}}]}
        res = mock.Mock(status_code=200, json=lambda: ups)
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}), \
                mock.patch("requests.get", return_value=res) as get:
            self.assertEqual(len(stats.pull_replies()), 1)
            stats.pull_replies()
            self.assertEqual(get.call_args.kwargs["params"]["offset"], 7, "읽은 답장은 다시 안 읽음")
        self.assertEqual(stats._read("daily.csv", stats.DAILY_COLS)[0]["visitors"], "35")


class Report(Base):
    def rows(self, n):
        t = [("청약통장 담보대출 한도", 90), ("주담대 금리 비교 기준", 80), ("마이너스통장 이자 계산", 85),
             ("항공권 가격 할인 1월부터", 5), ("장바구니 물가 12월 상승", 6), ("배달 할인 12월까지", 4)][:n]
        return [{"date": f"2026-12-2{i + 1}", "title": x, "category": "경제", "type": "info_money", "url": "", "views": str(v),
                 "likes": "", "comments": ""} for i, (x, v) in enumerate(t)]

    def test_weekly_and_guidance(self):
        stats.record("방문 20 이웃 28", dt.datetime(2026, 12, 22, 9, tzinfo=stats.KST))
        stats.record("방문 40 이웃 30", dt.datetime(2026, 12, 25, 9, tzinfo=stats.KST))
        stats._write("posts.csv", stats.POST_COLS, self.rows(6))
        text = stats.save_weekly(dt.date(2026, 12, 28))
        self.assertIn("하루 평균 30명", text)
        self.assertIn("대출·금리", stats.guidance())
        self.assertIn("소비·물가", stats.guidance())

    def test_too_little_data_changes_nothing(self):
        stats._write("posts.csv", stats.POST_COLS, self.rows(3))
        self.assertIn("기존 계획대로", stats.save_weekly(dt.date(2026, 12, 28)))
        self.assertEqual(stats.guidance(), "")

    def test_goal(self):
        stats.record("방문 16", PM)
        r = stats.goal(dt.date(2026, 12, 29))
        c = r["table"][3][26]
        self.assertEqual(c["alive"], 3 * 26 + 11 * 8)
        self.assertAlmostEqual(c["alive"] * c["need"], 400)
        self.assertAlmostEqual(r["per_post"], 16 * 0.8 / 50)

    def test_goal_without_data(self):
        with mock.patch.object(stats, "_read", return_value=[]):
            self.assertIn("0명", stats.goal_text(dt.date(2026, 12, 29), short=True))


if __name__ == "__main__":
    unittest.main()
