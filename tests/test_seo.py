"""검색 유입 규칙·관련 글 링크 시험:  python -m unittest discover -s tests -v"""
import datetime as dt, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import related, render_kit, seo  # noqa: E402

GOOD = """[제목]
청약통장 담보대출 한도와 이자, 12월 31일까지 비교

[태그]
#청약통장담보대출 #청약통장해지 #예금담보대출

[카테고리]
일상

[본문]
[대표이미지]

> 청약통장 담보대출은 통장을 깨지 않고 빌리는 방법이에요.

도입이에요.

▶ 청약통장 담보대출 한도는 얼마일까요

내용이에요.

▶ 청약통장 해지와 다른 점

내용이에요.

▶ 자주 묻는 질문

Q. 가입 기간이 유지되나요?
A. 유지돼요.

Q. 어디서 신청하나요?
A. 가입한 은행이에요.

급할 때 청약통장, 깨는 쪽 vs 담보대출 쪽 어느 쪽이세요?

[출처]
- 은행, 안내, https://example.go.kr
"""


def title(t, tags, kind="info", theme="info_money", basis="", today="2026-12-28", recent=()):
    return " / ".join(seo.check_title(t, tags, kind, theme, basis, today, list(recent)))


class Title(unittest.TestCase):
    def test_brief(self):
        ok = "뉴욕증시 반도체 급락 이유, 12월 28일 마감"
        self.assertEqual(title(ok, ["뉴욕증시"], "us_brief", "", "2026-12-28"), "")
        self.assertIn("실제 마감일", title(ok, ["뉴욕증시"], "us_brief", "", "2026-12-29"))
        self.assertIn("브리핑 제목은", title("뉴욕증시 3대 지수 상승, 반도체만 밀렸어요", ["뉴욕증시"], "us_brief"))
        self.assertEqual(title("이번 주 경제 일정: FOMC 의사록 (12/28~1/2)", ["이번주경제일정"], "us_brief", "schedule"), "")

    def test_brief_direction(self):
        up = {"^GSPC": 0.71, "^IXIC": 0.63, "^DJI": 0.86, "^SOX": -0.9}
        self.assertTrue(seo.brief_direction("뉴욕증시 쿠바 공습 선물 급락, 12월 24일 마감", up))
        self.assertTrue(seo.brief_direction("뉴욕증시 급락 이유, 12월 24일 마감", up))
        self.assertFalse(seo.brief_direction("뉴욕증시 반도체 하락 이유, 12월 24일 마감", up))
        self.assertFalse(seo.brief_direction("뉴욕증시 3대 지수 상승, 12월 24일 마감", up))

    def test_rules(self):
        self.assertIn("꼬리말", title("청약통장 담보대출 한도, 신청 전 확인할 것", ["청약통장"]))
        self.assertIn("앞쪽에", title("급전 필요할 때 1월부터 바뀌는 신청 방법과 청약통장", ["청약통장"]))
        self.assertIn("기한", title("청약통장 담보대출 한도 3가지 비교하는 법", ["청약통장"], theme="info_life"))
        self.assertIn("이미 지남", title("자동차세 연납 신청 방법, 12월 20일까지", ["자동차세연납"]))
        self.assertIn("끝남", title("예금 이자 계산 방법 2가지 정리", ["예금이자"], recent=["가 정리", "나 정리"]))


class Body(unittest.TestCase):
    def check(self, raw, platform="naver"):
        return " / ".join(seo.check(raw, "info", "info_life", platform, "1999-01-01-0000"))

    def test_good(self):
        self.assertEqual(self.check(GOOD), "")

    def test_missing_parts(self):
        self.assertIn("자주 묻는 질문", self.check(GOOD.replace("Q. 어디서 신청하나요?\nA. 가입한 은행이에요.", "")))
        self.assertIn("고르는 형식", self.check(GOOD.replace("깨는 쪽 vs 담보대출 쪽 어느 쪽이세요?", "써 보셨나요?")))
        self.assertIn("매수·매도", self.check(GOOD.replace("깨는 쪽 vs 담보대출 쪽 어느 쪽이세요?", "살까 vs 팔까 어느 쪽이세요?")))
        self.assertIn("소제목", self.check(GOOD.replace("▶ 청약통장 해지와 다른 점", "▶ 다른 점")))


class Evergreen(unittest.TestCase):
    def test_used_and_season(self):
        titles = [t["title"] for t in seo.evergreen_topics("2027-01-05-1135", 40)]
        self.assertTrue(any("연납" in t for t in titles))
        self.assertFalse(any("재산세" in t for t in titles))

    def test_pool_is_valid_and_big_enough(self):
        ts = seo.load_yaml(ROOT / "config" / "evergreen.yaml")["topics"]
        self.assertEqual(len({t["title"] for t in ts}), len(ts))
        for t in ts:  # match 가 자기 제목·짧은 말을 잘못 잡지 않게
            self.assertTrue(t["match"] and all(len(str(k)) >= 3 for k in t["match"]), t["title"])
        self.assertGreater(len(seo.evergreen_topics("2026-12-29-1135", 999)), 60)

    def test_pillar_due(self):
        self.assertFalse(seo.pillars_due(dt.date(2026, 12, 28)))
        self.assertTrue(seo.pillars_due(dt.date(2027, 3, 1)))


class Links(unittest.TestCase):
    POSTS = [{"title": t, "url": f"https://b/{i}", "category": c, "date": ""} for i, (t, c) in enumerate([
        ("지수 추종 ETF 비교", "경제"), ("5대 은행 주담대 금리 상승", "경제"), ("수산물 가격 상승", "일상"),
        ("뉴욕증시 마감 12월 23일", "오늘의 브리핑"), ("마이너스통장과 신용대출 차이", "경제")])]

    def setUp(self):
        self.old, related.load_index = related.load_index, lambda p: self.POSTS

    def tearDown(self):
        related.load_index = self.old

    def test_pick(self):
        got = [p["title"] for p in related.pick("청약통장 담보대출 비교", "#청약통장 #대출", "일상", "naver")]
        self.assertEqual(len(got), 2)
        self.assertNotIn("수산물 가격 상승", got)
        etf = [p["title"] for p in related.pick("ISA 계좌 비과세 한도", "#ISA계좌", "경제", "naver")]
        self.assertEqual(etf[0], "지수 추종 ETF 비교", "기둥 글이 먼저")
        brief = [p["title"] for p in related.pick("뉴욕증시 반도체 급락 이유, 12월 28일 마감", "#뉴욕증시", "오늘의 브리핑", "naver")]
        self.assertNotIn("뉴욕증시 마감 12월 23일", brief)

    def test_insert_middle_and_end(self):
        body = "".join(f'<p style="x"><b>▶ {i}</b></p><p>글</p>' for i in range(4))
        out = render_kit.insert_related(body, self.POSTS[:3])
        self.assertLess(out.index("https://b/0"), out.index("▶ 2"))
        self.assertGreater(out.index("https://b/1"), out.index("▶ 3"))
        self.assertEqual(render_kit.insert_related(body, []), body)


if __name__ == "__main__":
    unittest.main()
