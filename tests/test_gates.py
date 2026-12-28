"""품질 게이트 시험:  python -m unittest discover -s tests -v   (인터넷·API 사용 안 함)"""
import json, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import gates as g  # noqa: E402
import verify_publish as v  # noqa: E402

LINK = "https://www.mk.co.kr/news/economy/1"


def numbers(body, summary, facts=(), scope_src=f"- 매일경제, 기사, {LINK}"):
    with tempfile.TemporaryDirectory() as d:
        batch = {"items": [{"link": LINK, "title": "기사", "summary": summary}]}
        src = g.Sources(Path(d) / "x.json", batch, fetch=False)
        return g.check_numbers(body, "", scope_src, list(facts), src)[0]


class Unfinished(unittest.TestCase):
    def test_reported_sentences_blocked(self):
        for s in ["국내 일정은 원문 확인이 안 돼 표에 넣지 못했어요.",
                  "대주주 기준 금액이나 세율은 제가 이번에 확인하지 못했어요.",
                  "제가 원문을 열어 확인하지 못했어요.",
                  "같은 상품인지는 확인하지 못했으니 다시 보세요.",
                  "이 글에서는 한도나 금리를 따로 적지 않았어요."]:
            self.assertTrue(g.unfinished_phrases(s), s)

    def test_normal_news_passes(self):
        for s in ["구체적인 위협이 확인되지 않은 상태에서 공포가 앞서 나타난 현상입니다.",
                  "청문회에서 새로운 악재가 나오지 않았다는 점이 안도감으로 작용했습니다.",
                  "가입 전에 은행에서 금리를 확인하세요.", "출시일은 아직 정해지지 않았어요."]:
            self.assertFalse(g.unfinished_phrases(s), s)


class Numbers(unittest.TestCase):
    def test_parse(self):
        for s, want in {"5천900억": 5.9e11, "1만364": 10364, "3조 7000억": 3.7e12, "115만 2천": 1152000}.items():
            self.assertAlmostEqual(g.key_numbers(s + "원")[0]["value"], want, msg=s)

    def test_missing_from_source_blocked(self):
        self.assertTrue(numbers("금리는 연 3.9%예요.", "금리는 연 4.5%"))
        self.assertFalse(numbers("금리는 연 4.5%예요.", "금리는 연 4.5%"))

    def test_aggregate_needs_scope(self):
        body = "청약통장 담보대출은 5900억원 가까이 돼요."
        fact = {"value": "5900억원", "target": "5대 은행 잔액", "scope": "전체 규모", "source": LINK, "quote": "5대 은행 마통 잔액 5900억"}
        self.assertTrue(numbers(body, "마통 5900억 육박"))
        self.assertTrue(numbers(body, "마통 5900억 육박", [fact]), "본문에 누구 값인지 없으면 차단")
        self.assertFalse(numbers("5대 은행 잔액을 합치면 5900억원 가까이 돼요.", "마통 5900억 육박", [fact]))
        self.assertTrue(numbers("5대 은행 잔액은 5900억원", "5900억", [{**fact, "scope": "1인·1건 기준"}]))

    def test_quote_must_hold_the_number(self):
        fact = {"value": "250만원", "target": "기본공제", "scope": "일정·기준", "source": LINK, "quote": "29일까지 매도해야"}
        self.assertTrue(numbers("기본공제는 250만원이에요.", "공제 250만원", [fact]))
        self.assertFalse(numbers("기본공제는 250만원이에요.", "공제 250만원", [{**fact, "quote": "기본공제 250만원"}]))
        big = {"value": "5900억원", "target": "5대 은행 잔액", "scope": "전체 규모", "source": LINK, "quote": "5900억 육박"}
        self.assertTrue(numbers("5대 은행 잔액은 5900억원이에요.", "5900억", [big]), "인용문에 누구 값인지 없으면 차단")

    def test_small_number_named_once_is_enough(self):
        fact = {"value": "22%", "target": "양도세율", "scope": "비율·지표", "source": LINK, "quote": "22%의 세율"}
        body = "22%를 곱해요.\n\n가\n\n나\n\n다\n\n양도세율은 22%예요."
        self.assertFalse(numbers(body, "22%", [fact]))
        self.assertTrue(numbers("22%를 곱해요.", "22%", [fact]))

    def test_calculation_example(self):
        fact = {"value": "75만원", "target": "이자", "scope": "계산 예시", "formula": "1억×0.75%"}
        self.assertFalse(numbers("예를 들어 이자는 75만원 늘어요.", "", [fact]))
        self.assertTrue(numbers("이자는 75만원 늘어요.", "", [fact]))


class Tags(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(g.normalize_tags("#S&P500 #K-패스 #미국 증시 #sp500 #0.75%p"), "#SP500 #K패스 #미국증시")


class Duplicate(unittest.TestCase):
    def meta(self, title, tags, cat="경제"):
        return {"title": title, "tags": [g._norm(t) for t in tags], "category": cat}

    def test_same_keyword(self):
        a = self.meta("5세대 실손보험 갈아타기, 따져볼 것 5가지", ["실손보험", "5세대실손"])
        b = self.meta("내년 실손보험료 9.2% 오른대요, 내 보험 확인법", ["실손보험료", "실손보험인상"])
        c = self.meta("카드론 금리, 왜 올랐을까요", ["카드론", "신용점수"])
        self.assertTrue(g.overlap(a, b))
        self.assertFalse(g.overlap(a, c))

    def test_basis(self):
        old = g.load_basis
        g.load_basis = lambda: {"2026-12-25-0735": "2026-12-24"}
        try:
            self.assertTrue(g.basis_used("2026-12-24", "2026-12-26"))
            self.assertFalse(g.basis_used("2026-12-24", "2026-12-25"), "같은 날 재실행은 허용")
            self.assertFalse(g.basis_used("2026-12-28", "2026-12-29"))
        finally:
            g.load_basis = old


RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><category><![CDATA[오늘의 브리핑]]></category><title><![CDATA[뉴욕증시 3대 지수 상승, 반도체만 밀렸어요]]></title>
<link><![CDATA[https://blog.naver.com/x/1?fromRss=true]]></link><description><![CDATA[본문 시작]]></description>
<pubDate>Mon, 28 Dec 2026 08:20:00 +0900</pubDate><tag><![CDATA[뉴욕증시,오늘의브리핑,S]]></tag></item>
<item><category><![CDATA[시사]]></category><title><![CDATA[배당락일 뜻, 연말 배당 받으려면 언제까지 사야 할까요]]></title>
<link>https://blog.naver.com/x/2</link><description><![CDATA[<img src="https://blogthumb.pstatic.net/a.png?type=s3">본문]]></description>
<pubDate>Mon, 28 Dec 2026 12:20:00 +0900</pubDate>
<tag><![CDATA[배당락일,배당기준일,연말배당,배당주,주식용어,코스피,폐장,대주주양도세,배당금]]></tag></item></channel></rss>"""


class Verify(unittest.TestCase):
    def test_report(self):
        posts = v.parse_rss(RSS)
        rows = {s: v.check(ROOT / f"drafts/2026-12-28-{s}-naver.txt", posts) for s in ("0735", "1135", "1635")}
        self.assertIn("목록 썸네일 없음", " ".join(rows["0735"]["problems"]))
        self.assertIn("깨진 태그: s", " ".join(rows["0735"]["problems"]))
        self.assertEqual(rows["0735"]["url"], "https://blog.naver.com/x/1")
        self.assertEqual(len(rows["1135"]["problems"]), 1)
        self.assertIn("카테고리가 다름", rows["1135"]["problems"][0])
        self.assertIn("찾지 못함", rows["1635"]["problems"][0])

    def test_moved_category_is_ok(self):
        """'일상'으로 나간 예전 글을 '생활'로 옮겨도 문제로 보지 않는다"""
        title = g.draft_meta(ROOT / "drafts/2026-12-28-1635-naver.txt")["title"]
        post = {"title": title, "url": "u", "published": "", "images": ["https://x.pstatic.net/a"], "tag_raw": "a", "text": ""}
        path = ROOT / "drafts/2026-12-28-1635-naver.txt"
        self.assertNotIn("카테고리", " ".join(v.check(path, [{**post, "category": "생활"}])["problems"]))
        self.assertIn("카테고리", " ".join(v.check(path, [{**post, "category": "경제"}])["problems"]))


if __name__ == "__main__":
    unittest.main()
