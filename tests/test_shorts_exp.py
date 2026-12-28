"""쇼츠 실험·리포트 시험 (인터넷·API 사용 안 함)"""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import shorts_exp as x  # noqa: E402
import shorts_report as rp  # noqa: E402
from common import load_yaml  # noqa: E402

CFG = load_yaml(ROOT / "config" / "shorts.yaml")
RULES = x.config()["rules"]


def rows(arm, n, stayed, avg=70.0, slot="us_close", band="2~5%"):
    return [{"arm": arm, "stayed": stayed, "avg_pct": avg, "slot": slot, "band": band}] * n


class Exp(unittest.TestCase):
    def test_band(self):
        self.assertEqual([x.band(v, [2, 5]) for v in (1.9, -2.0, 4.9, -5.0, None)], ["<2%", "2~5%", "2~5%", ">=5%", "-"])

    def test_assign_alternates_within_week(self):
        exp = {"id": "t", "arms": ["off", "on"]}
        for name in ("us_close", "kr_close", "us_pre"):
            slot = CFG["slots"][name]
            days = [d for d in (dt.date(2027, 1, 4) + dt.timedelta(days=i) for i in range(28)) if d.weekday() in slot["days"]]
            got = [x.assign(exp, name, slot, d) for d in days]
            self.assertLessEqual(abs(got.count("on") - got.count("off")), 2)   # 기간 양끝에서 짝이 잘릴 수 있음
            for i in range(0, 20, 5):
                self.assertEqual(set(got[i:i + 5]), {"on", "off"})

    def test_verdicts(self):
        v = lambda a, b: x.compare(a + b, ["off", "on"], RULES)["verdict"]  # noqa: E731
        self.assertTrue(v(rows("off", 9, 30), rows("on", 9, 50)).startswith("더 모으기"))
        self.assertEqual(v(rows("off", 10, 30), rows("on", 10, 35)), "채택: on")
        self.assertTrue(v(rows("off", 10, 30), rows("on", 10, 34)).startswith("연장"))
        self.assertTrue(v(rows("off", 10, 30), rows("on", 10, 40, avg=66)).startswith("연장"))
        self.assertTrue(v(rows("off", 20, 30), rows("on", 20, 34)).startswith("채택 안 함"))

    def test_stratified_not_fooled_by_mix(self):
        """on 이 유지율 높은 회차에 몰려도 같은 층끼리만 비교해야 한다"""
        r = rows("off", 10, 20, slot="kr_close") + rows("on", 2, 20, slot="kr_close") + rows("off", 2, 50) + rows("on", 10, 50)
        self.assertEqual(x.compare(r, ["off", "on"], RULES)["d_stayed"], 0)


class Report(unittest.TestCase):
    def test_build(self):
        exc = x.config()
        exc["experiments"][0]["status"] = "running"
        recs = []
        for i in range(20):
            t = dt.datetime(2027, 1, 4 + i // 2, 8, 0, tzinfo=rp.KST)
            m = {"views": 100 + i, "stayed": 30.0, "avg_pct": 70.0, "subs": 0, "search": i}
            recs.append({"slot": "us_close", "band": "2~5%", "title": f"제목{i}", "target": t.isoformat(), "uploaded_at": t.isoformat(),
                         "experiment": "reason_keyword", "arm": "on" if i % 2 else "off", "d3": m, "d7": m if i < 18 else None})
        text = rp.build(recs, 12000, CFG, exc, dt.date(2027, 1, 18))
        self.assertIn("더 모으는 중", text)
        self.assertNotIn("채택", text)          # 리포트는 판정하지 않는다
        self.assertIn("중앙값 108", text.replace("108.5", "108"))
        exc["rules"]["min_per_arm"] = 9
        self.assertIn("Studio 표를 내려받아", rp.build(recs, 12000, CFG, exc, dt.date(2027, 1, 18)))
        self.assertIn("아직 없어요", rp.build([], 0, CFG, exc, dt.date(2027, 1, 18)))


class Judge(unittest.TestCase):
    def table(self, text):
        d = tempfile.mkdtemp()
        p = Path(d) / "표 데이터.csv"
        p.write_text(text, encoding="utf-8-sig")
        return p

    def test_studio_table_to_verdict(self):
        recs, lines = [], ["콘텐츠,동영상 제목,조회수,계속 시청함 (%),평균 조회율 (%)", "합계,,999,30.0,70.0"]
        for i in range(24):
            arm = "on" if i % 2 else "off"
            t = dt.datetime(2027, 1, 4 + i // 2, 8, 0, tzinfo=rp.KST)
            recs.append({"video_id": f"v{i}", "slot": "us_close", "band": "2~5%", "target": t.isoformat(),
                         "experiment": "reason_keyword", "arm": arm})
            lines.append(f'v{i},"제목, 쉼표",100,{40 if arm == "on" else 30},71.5')
        st = rp.read_studio(self.table("\n".join(lines)))
        self.assertEqual(st["v1"], {"stayed": 40.0, "avg_pct": 71.5})
        self.assertIn("채택: on", rp.judge(recs, st, x.config(), dt.date(2027, 1, 30)))
        self.assertIn("더 모으기", rp.judge(recs, st, x.config(), dt.date(2027, 1, 14)))     # 7일 안 지난 편은 뺀다

    def test_missing_column_is_explained(self):
        with self.assertRaises(SystemExit) as e:
            rp.read_studio(self.table("콘텐츠,조회수\nv1,3"))
        self.assertIn("계속시청", str(e.exception))


if __name__ == "__main__":
    unittest.main()
