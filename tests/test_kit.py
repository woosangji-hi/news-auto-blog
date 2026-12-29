"""그래프·표·네이버 본문·붙여넣기 순서"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import draw  # noqa: E402
import render_kit as rk  # noqa: E402


class TableTest(unittest.TestCase):
    def test_change_cells(self):
        self.assertEqual(draw.change("-0.16", "등락률(%)"), ("▼ 0.16%", -1))
        self.assertEqual(draw.change("+81.82 (+0.84%)", "전 거래일 대비"), ("▲ 81.82 (0.84%)", 1))
        self.assertEqual(draw.change("-0.16", "금액"), ("-0.16", 0))
        self.assertEqual(draw.change("0.00", "등락률(%)"), ("0.00", 0))

    def test_comma_keeps_years(self):
        self.assertEqual(draw.comma("7418.97"), "7,418.97")
        self.assertEqual(draw.comma("2026"), "2026")
        self.assertEqual(draw.comma("2026년"), "2026년")

    def test_every_shape_draws(self):
        with tempfile.TemporaryDirectory() as d:
            for i, (kind, vals) in enumerate([("line", [5, 5, 5]), ("bar", [80, 50]), ("bar", [-1, -2]), ("hbar", [3, -2, 0]),
                                              ("bar", [1, 2, 3, 4, 5]), ("bar", [0, 0])]):
                draw.chart(Path(d) / f"{i}.png", {"title": "제목", "type": kind, "unit": "%", "labels": [f"항목{j}" for j in range(len(vals))],
                                                  "series": [{"name": "값", "values": vals}]}, rk.font_path("regular"), rk.font_path("bold"))
            draw.table(Path(d) / "t.png", {"title": "표", "headers": ["가", "나"], "rows": [["긴말" * 30, "1"]]},
                       rk.font_path("regular"), rk.font_path("bold"))


class NaverTest(unittest.TestCase):
    body = (f'<p style="{rk.P_STYLE}">첫 문장이에요. 7.1% 올랐어요. 끝이에요.</p>\n'
            f'<p style="{rk.H_STYLE}"><b>▶ 소제목</b></p>\n<p><img src="cover.png" data-ph="대표"></p>')

    def test_heading_without_blank_line(self):
        out, _ = rk.body_html("▶ 소제목이에요\n본문 첫 줄이에요.\n- 하나\n- 둘\n[표1]\n끝이에요.", {"표1": "<img>"})
        self.assertIn("<b>▶ 소제목이에요</b>", out)
        self.assertIn(">본문 첫 줄이에요.</p>", out)
        self.assertEqual(out.count("<li"), 2)
        self.assertIn("<img>", out)

    def test_line_breaks(self):
        out = rk.for_naver(self.body)
        self.assertIn("첫 문장이에요.<br>7.1% 올랐어요.<br>끝이에요.", out)
        self.assertIn("▶ 소제목", out)

    def test_steps_keep_order_and_never_publish(self):
        s = rk.paste_steps({"title": "제목", "category": "경제", "tags": "#가 #나"}, rk.for_naver(self.body), "naver", "https://x/kit/a/")
        self.assertLess(s.index("첫 문장이에요."), s.index("▶ 소제목"))
        self.assertLess(s.index("▶ 소제목"), s.index("https://x/kit/a/cover.png"))
        self.assertIn("모두 1개", s)
        self.assertIn("누르지 않고 멈춘다", s)


if __name__ == "__main__":
    unittest.main()
