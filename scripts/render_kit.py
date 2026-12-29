#!/usr/bin/env python3
"""네이버·티스토리 등에 '복사 → 붙여넣기'로 올릴 수 있는 발행 키트를 만든다.

입력
  naver/<stamp>.txt           : 본문 초안 ([제목]/[태그]/[본문]/[출처])
  naver/<stamp>.visuals.json  : 대표이미지 문구, 표, 그래프 데이터 (없으면 대표이미지만 생성)

출력 (site/kit/<stamp>/ → GitHub Pages로 배포되어 휴대폰·다른 PC에서도 열림)
  index.html     : 제목/태그/본문 복사 버튼, 이미지 개별 복사·저장 버튼
  cover.png      : 대표 이미지 (1080x1080, 직접 만든 이미지라 저작권 걱정 없음)
  chart-N.png    : 그래프
  table-N.png    : 표 이미지 (표 붙여넣기가 깨지는 에디터용 예비)

  python scripts/render_kit.py --naver naver/2026-11-19-0707.txt
  python scripts/render_kit.py --naver examples/sample-naver.txt --out site/kit/sample   # 예시
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import textwrap
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, load_yaml  # noqa: E402
from gates import normalize_tags  # noqa: E402
import related  # noqa: E402

import draw  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

# ── 색·글꼴 ────────────────────────────────────────────────
NAVY, INK, MUTED, LINE, PAPER = "#13294B", "#1F2937", "#6B7280", "#E5E7EB", "#FFFFFF"
ACCENT = "#E8A33D"

FONT_CANDIDATES = {
    "regular": [str(ROOT / "fonts" / "NanumGothic-Regular.ttf"), "/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "C:/Windows/Fonts/malgun.ttf",
                "/System/Library/Fonts/AppleSDGothicNeo.ttc"],
    "bold": [str(ROOT / "fonts" / "NanumGothic-Bold.ttf"), "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf", "C:/Windows/Fonts/malgunbd.ttf",
             "/System/Library/Fonts/AppleSDGothicNeo.ttc"],
}


def font_path(kind: str) -> str:
    for p in FONT_CANDIDATES[kind]:
        if Path(p).exists():
            return p
    raise SystemExit("한글 글꼴을 찾지 못했습니다. (리눅스: sudo apt-get install -y fonts-nanum)")


# ── 초안 파싱 ──────────────────────────────────────────────
def parse_draft(text: str) -> dict:
    parts, key = {}, None
    for line in text.splitlines():
        m = re.fullmatch(r"\[(제목|태그|카테고리|본문|출처)\]\s*", line.strip())
        if m:
            key = m.group(1)
            parts[key] = []
            continue
        if key:
            parts[key].append(line)
    get = lambda k: "\n".join(parts.get(k, [])).strip()  # noqa: E731
    return {"title": get("제목"), "tags": normalize_tags(get("태그")), "category": get("카테고리"),
            "body": get("본문"), "sources": get("출처")}


# ── 이미지 생성 ────────────────────────────────────────────
def wrap_ko(text: str, font, max_w: int, draw) -> list[str]:
    """띄어쓰기 단위로 줄바꿈 (한 글자만 다음 줄로 떨어지는 일이 없게). 한 단어가 너무 길 때만 글자 단위로 자른다."""
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= max_w:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        cur = ""
        for ch in word:  # 아주 긴 단어
            if draw.textlength(cur + ch, font=font) > max_w and cur:
                lines.append(cur)
                cur = ""
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def make_cover(out: Path, headline: str, sub: str, label: str, brand: str):
    W = H = 1080
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    bold, reg = font_path("bold"), font_path("regular")
    f_label, f_head = ImageFont.truetype(bold, 40), ImageFont.truetype(bold, 84)
    f_sub, f_brand = ImageFont.truetype(reg, 42), ImageFont.truetype(bold, 34)

    # 상단 라벨 칩
    pad = 22
    lw = d.textlength(label, font=f_label)
    d.rounded_rectangle((90, 110, 90 + lw + pad * 2, 110 + 72), radius=36, fill=ACCENT)
    d.text((90 + pad, 122), label, font=f_label, fill=NAVY)

    y = 260
    for line in wrap_ko(headline, f_head, W - 180, d)[:4]:
        d.text((90, y), line, font=f_head, fill=PAPER)
        y += 112
    y += 30
    d.rectangle((90, y, 210, y + 8), fill=ACCENT)
    y += 50
    for line in wrap_ko(sub, f_sub, W - 180, d)[:3]:
        d.text((90, y), line, font=f_sub, fill="#C9D3E3")
        y += 60
    d.text((90, H - 120), brand, font=f_brand, fill="#C9D3E3")
    img.save(out, optimize=True)


# ── 블로그 브랜드 그림 (세 주제: 오늘의 브리핑 · 경제 · 일상) ─────────────
BR_BG, BR_INK, BR_SUB = "#F7F4EE", "#13294B", "#5B6472"
TOPICS = [  # (아이콘, 색, 시간, 이름)
    ("brief", "#1F4E8C", "08:10", "오늘의 브리핑"),
    ("money", "#2F9E7A", "12:10", "경제·돈 정보"),
    ("life", "#E8833A", "17:10", "생활·일상 정보"),
]


def draw_icon(d, kind: str, x: int, y: int, s: int, color: str):
    """s×s 둥근 사각형 안에 흰색 그림: brief=오르는 선그래프, money=동전(₩), life=집"""
    d.rounded_rectangle((x, y, x + s, y + s), radius=int(s * 0.24), fill=color)
    w, u = "#FFFFFF", s / 100
    lw = max(2, int(7 * u))
    if kind == "brief":
        pts = [(x + 20 * u, y + 70 * u), (x + 40 * u, y + 52 * u), (x + 55 * u, y + 62 * u), (x + 80 * u, y + 32 * u)]
        d.line(pts, fill=w, width=lw, joint="curve")
        d.polygon([(x + 84 * u, y + 26 * u), (x + 68 * u, y + 30 * u), (x + 82 * u, y + 43 * u)], fill=w)
        d.line([(x + 18 * u, y + 80 * u), (x + 84 * u, y + 80 * u)], fill=w, width=max(1, lw // 2))
    elif kind == "money":
        d.ellipse((x + 20 * u, y + 20 * u, x + 80 * u, y + 80 * u), outline=w, width=lw)
        f = ImageFont.truetype(font_path("bold"), int(40 * u))
        d.text((x + 50 * u, y + 51 * u), "₩", font=f, fill=w, anchor="mm")
    else:
        d.polygon([(x + 50 * u, y + 18 * u), (x + 16 * u, y + 50 * u), (x + 84 * u, y + 50 * u)], fill=w)
        d.rectangle((x + 26 * u, y + 48 * u, x + 74 * u, y + 82 * u), fill=w)
        d.rectangle((x + 44 * u, y + 60 * u, x + 56 * u, y + 82 * u), fill=color)


def brand_canvas(W: int, H: int):
    img = Image.new("RGB", (W, H), BR_BG)
    d = ImageDraw.Draw(img)
    d.rectangle((0, H - max(6, H // 60), W, H), fill=BR_INK)  # 아래 남색 띠
    return img, d


def topic_row(d, x: int, y: int, s: int, gap: int, fsize: int, show_time=True):
    """아이콘 3개 + 시간·주제 글자를 가로로. 끝 x 좌표를 돌려줌"""
    fb, fr = ImageFont.truetype(font_path("bold"), fsize), ImageFont.truetype(font_path("regular"), int(fsize * 0.85))
    for kind, color, t, name in TOPICS:
        draw_icon(d, kind, x, y, s, color)
        tx = x + s + int(s * 0.22)
        if show_time:
            d.text((tx, y + s * 0.08), t, font=fr, fill=color)
            d.text((tx, y + s * 0.50), name, font=fb, fill=BR_INK)
            x = int(tx + max(d.textlength(name, font=fb), d.textlength(t, font=fr)) + gap)
        else:
            d.text((tx, y + s / 2), name, font=fb, fill=BR_INK, anchor="lm")
            x = int(tx + d.textlength(name, font=fb) + gap)
    return x


def make_outro(out: Path, platform: str, brand: str, tagline: str):
    """글 맨 끝 배너 (1080x360): 블로그 이름 · 세 주제와 시간 · 이웃추가/구독 유도"""
    W, H = 1080, 360
    img, d = brand_canvas(W, H)
    d.text((60, 40), brand, font=ImageFont.truetype(font_path("bold"), 56), fill=BR_INK)
    cta = "이웃추가하고 매일 받아보기" if platform == "naver" else "구독하고 매일 받아보기"
    f_cta = ImageFont.truetype(font_path("bold"), 28)
    cw = d.textlength(cta, font=f_cta)
    d.rounded_rectangle((W - 60 - cw - 48, 46, W - 60, 46 + 60), radius=30, fill=BR_INK)
    d.text((W - 60 - cw - 24, 76), cta, font=f_cta, fill="#FFFFFF", anchor="lm")
    topic_row(d, 60, 165, 100, 40, 28)
    d.text((60, 300), "매일 같은 시간, 확인된 숫자로 정리합니다", font=ImageFont.truetype(font_path("regular"), 24), fill=BR_SUB)
    img.save(out, optimize=True)


def make_chart(out: Path, spec: dict):
    draw.chart(out, spec, font_path("regular"), font_path("bold"))


def make_table_png(out: Path, spec: dict):
    draw.table(out, spec, font_path("regular"), font_path("bold"))


# ── 붙여넣기용 HTML ────────────────────────────────────────
P_STYLE = "font-size:16px;line-height:1.8;margin:0 0 16px;"
H_STYLE = "font-size:19px;font-weight:bold;margin:28px 0 12px;"
TH = "border:1px solid #D5DCE6;background:#13294B;color:#fff;padding:12px 14px;font-weight:bold;"
TD = "border:1px solid #D5DCE6;padding:12px 14px;"


def html_table(spec: dict, ph: str = "", img: str = "") -> str:
    """티스토리용 글자 표 (검색에 읽힘). 네이버는 그림 표를 쓴다."""
    # 에디터는 붙여넣을 때 CSS(style)를 상당 부분 지운다(실측: th 배경·td 여백 사라짐).
    # 그래서 HTML 속성(bgcolor·align·cellpadding)과 <b>·<font> 도 함께 넣어, CSS가 지워져도 모양이 남게 한다.
    heads, body_rows, dirs = draw.table_view(spec)
    num = draw.numeric_cols(body_rows)
    al = lambda j: "right" if num[j] else "left"  # noqa: E731
    head = "".join(f'<th style="{TH}text-align:{al(j)};" bgcolor="#13294B" align="{al(j)}"><font color="#ffffff"><b>{html.escape(h)}</b></font></th>'
                   for j, h in enumerate(heads))
    rows = []
    for r, ds in zip(body_rows, dirs):
        tds = []
        for j, (c, d) in enumerate(zip(r, ds)):
            t = html.escape(c)
            if d:
                t = f'<font color="{draw.UP if d > 0 else draw.DOWN}"><b>{t}</b></font>'
            elif j == 0:
                t = f"<b>{t}</b>"
            bg = ' bgcolor="#F3F6FB"' if j == 0 else ""
            tds.append(f'<td style="{TD}text-align:{al(j)};{"background:#F3F6FB;" if j == 0 else ""}"{bg} align="{al(j)}">{t}</td>')
        rows.append(f"<tr>{''.join(tds)}</tr>")
    note = f'<p style="font-size:13px;color:#6B7280;margin:6px 0 20px;">{html.escape(spec.get("note", ""))}</p>'
    return (f'<p style="{P_STYLE}"><b>📊 {html.escape(spec["title"])}</b></p>'
            f'<table data-ph="{html.escape(ph)}" data-img="{html.escape(img)}" border="1" cellpadding="10" cellspacing="0" width="100%" '
            f'style="border-collapse:collapse;width:100%;margin:0 0 4px;"><thead><tr>{head}</tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table>{note}")


def table_alt(spec: dict) -> str:
    """그림 표의 내용을 글자로 (화면 낭독기·검색용 설명)"""
    heads, rows, _ = draw.table_view(spec)
    return spec["title"] + ": " + " / ".join(", ".join(f"{h} {c}" for h, c in zip(heads, r)) for r in rows)


# ── 네이버 가독성 ──────────────────────────────────────────
BLANK = "<p><br></p>"
SENT_RE = re.compile(r"(?<=[요죠다까][.?!])\s+")


def for_naver(body: str) -> str:
    """네이버 에디터는 문단 간격(CSS)을 지우므로 빈 줄을 직접 넣고, 휴대폰에서 읽기 쉽게 문장마다 줄을 바꾼다."""
    out = []
    for part in re.split(r"\n(?=<)", body):
        if part.startswith(f'<p style="{P_STYLE}">') and "<a " not in part:
            part = SENT_RE.sub("<br>", part)
        if part.startswith(f'<p style="{H_STYLE}"><b>▶'):  # 소제목: 한 줄 더 띄우고 색을 입힌다
            t = re.sub(r"<[^>]+>", "", part).lstrip("▶ ")
            out += [BLANK, f'<p style="{H_STYLE}"><b><span style="font-size:19px;color:#13294B;"><font color="#13294B">▶ {t}</font></span></b></p>', BLANK]
            continue
        part = re.sub(r"<b>(?!Q\d?[.:])(.+?)</b>", r'<b><span style="background-color:#FFF3C4;">\1</span></b>', part) \
            if part.startswith(f'<p style="{P_STYLE}">') and "👉" not in part else part
        out += [part, BLANK]
    # 간격은 빈 줄로 넣었으니 CSS 간격은 없앤다 (키트 화면이 실제 네이버 모습과 같아지게)
    return "\n".join(out).replace("margin:0 0 16px;", "margin:0;").replace("margin:28px 0 12px;", "margin:0;")


def img_tag(src: str, alt: str, ph: str = "") -> str:
    return (f'<p style="text-align:center;margin:0 0 20px;"><img src="{src}" alt="{html.escape(alt)}" '
            f'data-ph="{html.escape(ph or alt)}" style="max-width:100%;"></p>')


def inline(text: str) -> str:
    """**굵게** → <b>, 나머지는 그대로 escape"""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text))


QUOTE_STYLE = ("margin:0 0 22px;padding:14px 18px;border-left:4px solid #E8A33D;background:#FFF8EC;"
               "font-size:16px;line-height:1.8;")


def split_blocks(body: str) -> str:
    """소제목·그림 자리·목록·인용의 앞뒤에 빈 줄을 넣는다. 초안에 빈 줄이 빠져도 본문이 소제목에 붙어 통째로 굵어지지 않게."""
    def kind(x):
        x = x.strip()
        if re.match(r"▶|#{2,3} ", x) or re.fullmatch(r"\[(대표이미지|표\d+|그래프\d+)\]", x):
            return "alone"
        return "list" if re.match(r"[-•] ", x) else "quote" if x.startswith(">") else "text"

    out, prev = [], None
    for ln in body.strip().splitlines():
        if not ln.strip():
            prev = None
        else:
            k = kind(ln)
            if prev and (k != prev or k == "alone"):
                out.append("")
            prev = k
        out.append(ln)
    return "\n".join(out)


def body_html(body: str, assets: dict) -> tuple[str, set]:
    used, out = set(), []
    body = split_blocks(body)
    for para in re.split(r"\n\s*\n", body.strip()):
        line = para.strip()
        lines = [x.strip() for x in line.splitlines() if x.strip()]
        m = re.fullmatch(r"\[(대표이미지|표\d+|그래프\d+)\]", line)
        if m and m.group(1) in assets:
            used.add(m.group(1))
            out.append(assets[m.group(1)])
        elif lines and re.match(r"Q\d?[.:] ?", lines[0]):  # 자주 묻는 질문: 질문은 굵게, 답은 아래 줄
            out.append(f'<p style="{P_STYLE}">' + "<br>".join(
                f"<b>{inline(x)}</b>" if re.match(r"Q\d?[.:] ?", x) else inline(x) for x in lines) + "</p>")
        elif line.startswith("▶"):
            out.append(f'<p style="{H_STYLE}"><b>{inline(line)}</b></p>')
        elif re.match(r"#{2,3} ", line):  # ## 소제목 / ### 작은 소제목 → h2/h3 (티스토리 검색용)
            lv = 2 if line.startswith("## ") else 3
            size = "21px" if lv == 2 else "18px"
            out.append(f'<h{lv} style="{H_STYLE}font-size:{size};">{inline(line.lstrip("#").strip())}</h{lv}>')
        elif lines and all(x.startswith(">") for x in lines):  # > 요약 상자 (에디터에서 인용구로 붙음)
            inner = "<br>".join(inline(x.lstrip(">").strip()) for x in lines)
            out.append(f'<blockquote style="{QUOTE_STYLE}">{inner}</blockquote>')
        elif lines and all(re.match(r"[-•] ", x) for x in lines):  # - 목록
            items = "".join(f'<li style="margin:0 0 6px;">{inline(x[2:].strip())}</li>' for x in lines)
            out.append(f'<ul style="{P_STYLE}padding-left:22px;">{items}</ul>')
        elif line:
            out.append(f'<p style="{P_STYLE}">' + "<br>".join(inline(x) for x in line.splitlines()) + "</p>")
    return "\n".join(out), used


def related_link(p: dict) -> str:
    return f'<a href="{html.escape(p["url"])}">{html.escape(p["title"])}</a>'


def insert_related(body: str, posts: list) -> str:
    """관련 글 링크: 첫 번째는 본문 가운데 소제목 앞, 나머지는 본문 끝"""
    if not posts:
        return body
    heads = [m.start() for m in re.finditer(r'<p style="[^"]*"><b>▶|<h2 ', body)]
    rest = posts
    if len(heads) >= 3:
        at = heads[len(heads) // 2]
        body = (body[:at] + f'<p style="{P_STYLE}">👉 <b>같이 보면 좋은 글</b><br>{related_link(posts[0])}</p>\n' + body[at:])
        rest = posts[1:]
    if rest:
        body += (f'\n<p style="{H_STYLE}font-size:17px;"><b>이어서 읽어 보세요</b></p>\n<ul style="{P_STYLE}padding-left:22px;">'
                 + "".join(f'<li style="margin:0 0 6px;">{related_link(p)}</li>' for p in rest) + "</ul>")
    return body


def sources_html(sources: str) -> str:
    """[출처] 를 본문 끝 '출처' 단락으로 (한 번 복사로 같이 붙게). 'URL' 은 링크로."""
    items = []
    for raw in sources.splitlines():
        s = raw.strip().lstrip("-•").strip()
        if not s:
            continue
        m = re.search(r"https?://\S+", s)
        if m:
            label = s[:m.start()].rstrip(" ,·:") or m.group(0)
            items.append(f'<li style="margin:0 0 4px;">{html.escape(label)} — '
                         f'<a href="{html.escape(m.group(0))}">{html.escape(m.group(0))}</a></li>')
        else:
            items.append(f'<li style="margin:0 0 4px;">{html.escape(s)}</li>')
    if not items:
        return ""
    return (f'<p style="{H_STYLE}font-size:16px;"><b>출처</b></p>'
            f'<ul style="font-size:13px;line-height:1.7;color:#6B7280;padding-left:20px;margin:0 0 20px;">{"".join(items)}</ul>')


PAGE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>발행 키트 · __TITLE__</title>
<style>
:root{--bg:#F4F6F9;--card:#fff;--ink:#1F2937;--muted:#6B7280;--line:#E5E7EB;--navy:#13294B;--ok:#2F9E7A}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,"Malgun Gothic","Apple SD Gothic Neo",sans-serif}
.wrap{max-width:820px;margin:0 auto;padding:20px 16px 80px}
h1{font-size:20px;margin:0 0 4px}.sub{color:var(--muted);margin:0 0 18px;font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;margin:0 0 14px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.k{font-size:12px;font-weight:700;color:var(--muted);letter-spacing:.04em;margin:0 0 6px}
.v{font-size:16px;word-break:keep-all}
button,.btn{appearance:none;border:0;border-radius:8px;background:var(--navy);color:#fff;font:600 14px system-ui,sans-serif;padding:9px 14px;cursor:pointer;text-decoration:none;display:inline-block}
button.ghost,.btn.ghost{background:#fff;color:var(--navy);border:1px solid var(--navy)}
.done{background:var(--ok)!important;color:#fff!important}
.steps{margin:0;padding-left:20px;color:var(--muted);font-size:13px}
.bar{position:sticky;top:0;z-index:5;display:flex;gap:8px;flex-wrap:wrap;background:var(--bg);padding:10px 0;margin:0 0 6px}
.bar button{flex:1 1 auto;padding:12px 10px;font-size:15px}.bar .main{flex:2 1 220px;background:#E8A33D;color:#13294B}.bar .mob{display:flex;gap:8px;flex-wrap:wrap;align-items:center;width:100%}.bar .mob span{font-size:12px;color:var(--muted)}.bar .mob button{flex:1 1 140px;background:#2F9E7A;color:#fff}
#post{background:#fff;border:1px dashed #94A3B8;border-radius:8px;padding:18px;margin-top:10px}
.imgs{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}
.imgs figure{margin:0;border:1px solid var(--line);border-radius:10px;padding:8px;background:#fff}
.imgs img{width:100%;display:block;border-radius:6px}.imgs figcaption{font-size:13px;margin:6px 0}
pre{white-space:pre-wrap;font:13px/1.6 ui-monospace,Consolas,monospace;margin:0}
</style></head><body><div class="wrap">
<h1>__TITLE__</h1>
<p class="sub">__STAMP__ 발행 키트 · 이 페이지는 검색에 노출되지 않습니다.</p>

<div class="bar __PLATFORM__">
<button data-copy-text="t">① 제목</button>
<button id="copyAll" class="main">② 본문 한 번에 (PC)</button>
<button data-copy-text="tags">③ 태그</button>
<div class="mob"><span>AI 자동화</span>
<button id="copySteps">🤖 넣는 순서 전체 복사</button><a class="btn ghost" href="steps.txt">순서 보기</a></div>
<div class="mob"><span>휴대폰 앱</span>
<button id="savePhotos">📷 사진 한 번에 저장</button>
<button id="copyText">② 글 한 번에</button></div>
</div>
<div class="card"><ol class="steps">
<li><b>PC</b>: <b>① 제목</b> → 제목 칸, <b>② 본문 한 번에 (PC)</b> → 본문 칸(그림·표·출처가 같이 들어감), <b>③ 태그</b> → 태그 칸.</li>
<li><b>휴대폰 앱</b>: <b>📷 사진 한 번에 저장</b> → 갤러리에 01, 02… 순서로 저장. <b>② 글 한 번에</b> → 본문에 붙여넣기.
글 속 <b>📷 사진 1</b>, <b>📷 사진 2</b>… 줄에 커서를 두고 같은 번호 사진을 넣은 뒤 그 표시 줄을 지우세요.</li>
<li>카테고리를 <b>__CATEGORY__</b> 로 고르고, 첫 문단에 내 생각 한두 줄을 더하세요.</li>
<li><b>발행 전 확인</b>: 맨 위 그림을 눌러 <b>[대표]</b> 표시가 켜져 있는지 보세요. 꺼져 있으면 목록에 썸네일이 안 나옵니다.</li>
<li>그림이 빠졌다면(주로 휴대폰 앱) 아래 <b>이미지</b>에서 [저장] 후 그 자리에 사진 첨부.</li>
</ol></div>

<div class="card"><p class="k">제목</p><div class="row"><span class="v" id="t">__TITLE__</span>
<button data-copy-text="t">제목 복사</button></div></div>

<div class="card"><p class="k">카테고리</p><span class="v"><b>__CATEGORY__</b></span></div>

<div class="card"><p class="k">태그</p><div class="row"><span class="v" id="tags">__TAGS__</span>
<button class="ghost" data-copy-text="tags">태그 복사</button></div></div>

<div class="card"><div class="row" style="justify-content:space-between"><p class="k" style="margin:0">본문 (그림·표 포함)</p>
<div class="row"><button id="copyPost">본문 한 번에 복사</button>
<button class="ghost" id="copyPlain">글자만 복사 (휴대폰)</button></div></div>
<p class="sub" style="margin:8px 0 0">휴대폰 블로그 앱에서는 그림이 같이 붙지 않을 수 있어요. 그때는 [글자만 복사] 후 아래 이미지를 저장해 [그래프1]·[표1] 자리에 첨부하세요.</p>
<div id="post">__BODY__</div></div>

<div class="card"><p class="k">이미지 (개별 복사·저장)</p><div class="imgs">__IMAGES__</div></div>

<div class="card"><p class="k">출처 (본문 맨 아래에 붙여넣기 권장)</p><pre id="src">__SOURCES__</pre>
<p style="margin:10px 0 0"><button class="ghost" data-copy-text="src">출처 복사</button></p></div>
</div>
<script>
function flash(b,msg){const o=b.textContent;b.textContent=msg;b.classList.add('done');setTimeout(()=>{b.textContent=o;b.classList.remove('done')},1600)}
function selectNode(el){const r=document.createRange();r.selectNodeContents(el);const s=getSelection();s.removeAllRanges();s.addRange(r)}
document.querySelectorAll('[data-copy-text]').forEach(b=>b.addEventListener('click',async()=>{
  const el=document.getElementById(b.dataset.copyText);
  try{await navigator.clipboard.writeText(el.innerText.trim());flash(b,'복사됨')}catch(e){selectNode(el);document.execCommand('copy');flash(b,'복사됨')}
}));
// 본문 한 번에 복사: 그림 주소를 전체 주소로 바꾼 HTML + 글자판을 함께 클립보드에 넣는다
// (블로그 에디터가 붙여넣을 때 그림을 자기 서버로 가져가게 하려면 전체 주소가 필요)
async function copyAll(btn){
  const clone=document.getElementById('post').cloneNode(true);
  clone.querySelectorAll('img').forEach(i=>{i.setAttribute('src',new URL(i.getAttribute('src'),location.href).href)});
  const htmlStr=clone.innerHTML;
  const txt=[...clone.childNodes].map(n=>(n.textContent||'').trim()).filter(Boolean).join('\\n\\n');
  try{
    await navigator.clipboard.write([new ClipboardItem({'text/html':new Blob([htmlStr],{type:'text/html'}),
      'text/plain':new Blob([txt],{type:'text/plain'})})]);
  }catch(err){selectNode(document.getElementById('post'));document.execCommand('copy');getSelection().removeAllRanges()}
  flash(btn,'복사됨 · 본문에 붙여넣기')
}
document.getElementById('copyPost').addEventListener('click',e=>copyAll(e.target));
document.getElementById('copyAll').addEventListener('click',e=>copyAll(e.target));
// 본문 속 그림·표를 나오는 순서대로: 사진 번호 = 저장되는 파일 번호
function photoList(){
  return [...document.getElementById('post').querySelectorAll('img,table')].map((el,i)=>({
    src: el.tagName==='IMG'?el.getAttribute('src'):el.dataset.img,
    label: (el.dataset.ph||el.alt||'사진').replace(/[^0-9A-Za-z가-힣]/g,''), n:i+1}));
}
function plainText(){
  // 그림·표 자리는 '📷 사진 N' 표시로 남겨 휴대폰에서 같은 번호 사진을 넣을 위치를 알 수 있게 한다
  const clone=document.getElementById('post').cloneNode(true); let n=0;
  clone.querySelectorAll('img,table').forEach(el=>{n++;const m=document.createElement('p');m.textContent='📷 사진 '+n+' ('+(el.dataset.ph||el.alt||'')+')';el.replaceWith(m)});
  // 글자만 복사할 때는 링크가 사라지므로 주소를 글자로 붙인다 (네이버 앱이 주소를 링크로 바꿔 줌)
  clone.querySelectorAll('a').forEach(a=>{const h=a.getAttribute('href');if(a.textContent.trim()!==h)a.textContent=a.textContent.trim()+' '+h});
  const out=[];
  [...clone.children].forEach(el=>{
    if(el.tagName==='UL'){out.push([...el.children].map(li=>'• '+li.textContent.trim()).join('\\n'))}
    else{const c=el.cloneNode(true);c.querySelectorAll('br').forEach(b=>b.replaceWith('\\n'));const t=c.textContent.trim();if(t)out.push(t)}
  });
  return out.join('\\n\\n');
}
async function copyText(btn){
  const txt=plainText();
  try{await navigator.clipboard.writeText(txt)}catch(err){const ta=document.createElement('textarea');ta.value=txt;document.body.appendChild(ta);ta.select();document.execCommand('copy');ta.remove()}
  flash(btn,'복사됨 · 본문에 붙여넣기')
}
document.getElementById('copyText').addEventListener('click',e=>copyText(e.target));
document.getElementById('savePhotos').addEventListener('click',async e=>{
  const b=e.target, list=photoList().filter(p=>p.src); b.textContent='준비 중…';
  const files=await Promise.all(list.map(async p=>{const blob=await (await fetch(p.src)).blob();
    return new File([blob],String(p.n).padStart(2,'0')+'_'+p.label+'.png',{type:'image/png'})}));
  b.textContent='📷 사진 한 번에 저장';
  // 휴대폰: 공유 창 → '이미지 n개 저장' 한 번으로 갤러리에 순서대로. PC: 파일로 차례로 내려받기
  if(navigator.canShare&&navigator.canShare({files})){try{await navigator.share({files});flash(b,'저장 완료');return}catch(err){if(err.name==='AbortError')return}}
  for(const f of files){const a=document.createElement('a');a.href=URL.createObjectURL(f);a.download=f.name;document.body.appendChild(a);a.click();a.remove();await new Promise(r=>setTimeout(r,350))}
  flash(b,files.length+'장 저장됨');
});
document.getElementById('copySteps').addEventListener('click',async e=>{
  const t=await (await fetch('steps.txt')).text();
  try{await navigator.clipboard.writeText(t);flash(e.target,'복사됨 · AI에 붙여넣기')}catch(err){location.href='steps.txt'}
});
document.getElementById('copyPlain').addEventListener('click',e=>copyText(e.target));
document.querySelectorAll('[data-copy-img]').forEach(b=>b.addEventListener('click',async()=>{
  try{const blob=await (await fetch(b.dataset.copyImg)).blob();
    await navigator.clipboard.write([new ClipboardItem({[blob.type]:blob})]);flash(b,'복사됨')}
  catch(e){flash(b,'저장 버튼을 쓰세요')}
}));
</script></body></html>
"""


def site_base() -> str:
    cfg = load_yaml(ROOT / "site" / "_config.yml")
    return (cfg.get("url") or "").rstrip("/") + (cfg.get("baseurl") or "")


class _Blocks(HTMLParser):
    """본문 HTML 을 넣는 순서대로 [(종류, 내용)] 으로 푼다"""

    def __init__(self):
        super().__init__()
        self.out, self.buf, self.kind, self.href, self.depth = [], "", "", "", 0

    def flush(self):
        t = re.sub(r"[ \t]+", " ", self.buf).strip()
        if t:
            self.out.append(("소제목" if self.kind == "소제목" or t.startswith("▶") else self.kind or "본문", t))
        self.buf, self.kind = "", ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img":
            self.flush()
            self.out.append(("사진", (a.get("src", ""), a.get("data-ph", ""))))
        elif tag == "table":
            self.flush()
            self.out.append(("사진", (a.get("data-img", ""), a.get("data-ph", ""))))
            self.depth = 1
        elif self.depth:
            return
        elif tag in ("p", "blockquote", "ul", "h2", "h3"):
            self.flush()
            self.kind = {"blockquote": "인용구", "ul": "목록", "h2": "소제목", "h3": "소제목"}.get(tag, "본문")
        elif tag == "br":
            self.buf += "\n"
        elif tag == "li":
            self.buf += "\n• "
        elif tag == "a":
            self.href = a.get("href", "")

    def handle_endtag(self, tag):
        if tag == "table":
            self.depth = 0
        elif self.depth:
            return
        elif tag == "a":
            if self.href and not self.buf.rstrip().endswith(self.href):
                self.buf += "\n" + self.href
            self.href = ""
        elif tag in ("p", "blockquote", "ul", "h2", "h3"):
            self.flush()

    def handle_data(self, data):
        if not self.depth:
            self.buf += data.replace("\n", " ")


def paste_steps(draft: dict, body: str, platform: str, page_url: str) -> str:
    """자동화 AI(또는 사람)가 위에서부터 그대로 따라 하면 되는 순서표"""
    p = _Blocks()
    p.feed(body)
    p.flush()
    blog = {"naver": "네이버 블로그", "tistory": "티스토리"}[platform]
    photos = sum(k == "사진" for k, _ in p.out)
    cat = draft["category"] or "오늘의 브리핑"
    out = [f"# {blog} 글 올리기 순서", "",
           "## 꼭 지킬 것",
           "- 글자는 한 글자도 바꾸거나 더하지 않는다.",
           "- 로그인은 사람이 미리 해 둔다. 비밀번호를 묻거나 입력하지 않는다.",
           "- 마지막 [발행] 버튼은 누르지 않고 멈춘다. 사람이 확인하고 누른다.", "",
           "## 방법 A: 버튼으로 한 번에 (먼저 이것부터)",
           f"1. 키트 페이지를 연다: {page_url}",
           f"2. 다른 탭에서 {blog} 글쓰기를 연다. 작성 중인 글을 불러오겠냐고 물으면 '취소'를 고른다.",
           "3. 키트에서 [① 제목] 버튼을 누르고, 글쓰기의 제목 칸을 눌러 Ctrl+V 한다.",
           "4. 키트에서 [② 본문 한 번에 (PC)] 버튼을 누르고, 글쓰기의 본문 칸을 눌러 Ctrl+V 한다. 사진이 다 뜰 때까지 기다린다.",
           f"5. 사진·표가 모두 {photos}개 들어갔는지 센다. 모자라면 방법 B에서 빠진 사진 주소를 찾아 그 자리에 첨부한다.",
           "6. 맨 위 사진을 누르고 '대표'로 지정한다. 목록 썸네일이 된다.",
           f"7. 발행 창에서 카테고리를 '{cat}' 로 고른다.",
           "8. 태그를 하나씩 넣고 Enter 를 누른다 (# 는 빼고): " + ", ".join(t.lstrip("#") for t in draft["tags"].split()),
           "9. 공개 설정이 '전체공개'인지 보고 멈춘다. 사람에게 '확인 후 발행해 주세요'라고 알린다.", "",
           "## 방법 B: 하나씩 넣기 (붙여넣기가 안 될 때만)",
           "- 아래를 1번부터 차례로 한다. '내용' 아래 글자만 넣고, 번호와 [종류] 표시는 넣지 않는다.",
           "- [사진]은 주소의 그림을 내려받아 그 자리에 첨부한다. 주소를 글자로 넣지 않는다.",
           "- 블록과 블록 사이는 한 줄 띄운다.", ""]
    n = 0

    def step(kind, text):
        nonlocal n
        n += 1
        out.extend([f"### {n}. [{kind}]", text, ""])

    step("글쓰기 열기", f"{blog} 글쓰기 화면을 연다. 작성 중인 글을 불러오겠냐고 물으면 '취소'를 고른다.")
    step("제목", "내용:\n" + draft["title"])
    how = {"인용구": "인용구로 넣는다.", "소제목": "굵게, 본문보다 크게(19 정도).", "본문": "본문 글자로 넣는다.", "목록": "그대로 넣는다."}
    first = True
    for kind, val in p.out:
        if kind == "사진":
            src, ph = val
            step("사진", f"{page_url}{src}" + ("\n이 사진을 누르고 '대표'로 지정한다 (목록 썸네일)." if first else f"\n({ph})"))
            first = False
        else:
            step(kind, f"방법: {how[kind]}\n내용:\n{val}")
    step("카테고리", f"발행 창에서 '{cat}' 를 고른다.")
    step("태그", "하나씩 넣고 Enter 를 누른다. # 는 빼고 넣는다.\n내용:\n" + "\n".join(t.lstrip("#") for t in draft["tags"].split()))
    step("확인", "제목이 맞는지 / 첫 사진이 '대표'인지 / 사진이 모두 보이는지 / 카테고리와 태그가 맞는지 / 공개 설정이 '전체공개'인지 본다.")
    step("멈춤", "발행 버튼은 누르지 않는다. 사람에게 '확인 후 발행해 주세요'라고 알린다.")
    return "\n".join(out)


def build(naver_path: Path, out_dir: Path, visuals_path: Path | None = None) -> Path:
    bcfg = load_yaml(ROOT / "config" / "settings.yaml").get("brand", {})
    brand = bcfg.get("name") or load_yaml(ROOT / "site" / "_config.yml").get("title", "")
    platform = "tistory" if naver_path.stem.endswith("tistory") else "naver"
    draft = parse_draft(naver_path.read_text(encoding="utf-8"))
    visuals_path = visuals_path or naver_path.with_suffix(".visuals.json")
    vis = json.loads(visuals_path.read_text(encoding="utf-8")) if visuals_path.exists() else {}
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = out_dir.name

    images = []  # (file, caption)
    assets = {}

    cover = vis.get("cover", {})
    make_cover(out_dir / "cover.png", cover.get("headline") or draft["title"], cover.get("sub", ""),
               cover.get("label") or draft.get("category") or "오늘의 경제", brand)
    images.append(("cover.png", "대표 이미지"))
    assets["대표이미지"] = img_tag("cover.png", "대표 이미지", "대표이미지")

    for i, spec in enumerate(vis.get("charts", []), 1):
        key = spec.get("id") or f"그래프{i}"
        fn = f"chart-{i}.png"
        make_chart(out_dir / fn, spec)
        images.append((fn, spec["title"]))
        assets[key] = img_tag(fn, spec["title"], key)

    for i, spec in enumerate(vis.get("tables", []), 1):
        key = spec.get("id") or f"표{i}"
        fn = f"table-{i}.png"
        make_table_png(out_dir / fn, spec)
        images.append((fn, spec["title"] + " (표 이미지)"))
        assets[key] = img_tag(fn, table_alt(spec), key) if platform == "naver" else html_table(spec, key, fn)

    body, used = body_html(draft["body"], assets)
    if "대표이미지" not in used:
        body = assets["대표이미지"] + "\n" + body
    for key, frag in assets.items():  # 본문에 자리표시가 없던 그래프·표는 맨 끝에 붙임
        if key not in used and key != "대표이미지":
            body += "\n" + frag
    links = related.pick(draft["title"], draft["tags"], draft["category"], platform)
    body = insert_related(body, links)
    print(f"[kit] 관련 글 링크 {len(links)}개" + ("" if links else " — 맞는 글이 없음" if related.load_index(platform) else " — 발행 목록이 아직 없음 (네이버: verify-publish 를 한 번 실행)"))
    # 본문 끝: 출처 + 이웃추가/구독 배너 → [본문 한 번에 복사] 한 번으로 모두 붙게
    body += "\n" + sources_html(draft["sources"])
    make_outro(out_dir / "outro.png", platform, brand, bcfg.get("tagline", ""))
    images.append(("outro.png", "글 끝 배너"))
    body += "\n" + img_tag("outro.png", f"{brand} 구독 안내", "글끝배너")
    if bcfg.get("youtube"):
        body += (f'\n<p style="{P_STYLE}text-align:center;font-size:14px;color:#6B7280;">'
                 f'1분 시황 쇼츠 ▶ <a href="{html.escape(bcfg["youtube"])}">유튜브 「오늘의 시황」</a></p>')

    if platform == "naver":
        body = for_naver(body)
    page_url = f"{site_base()}/kit/{stamp}/"
    (out_dir / "steps.txt").write_text(paste_steps(draft, body, platform, page_url), encoding="utf-8", newline="\n")

    imgs_html = "".join(
        f'<figure><img src="{fn}" alt="{html.escape(cap)}"><figcaption>{html.escape(cap)}</figcaption>'
        f'<div class="row"><button data-copy-img="{fn}">복사</button>'
        f'<a class="btn ghost" href="{fn}" download>저장</a></div></figure>'
        for fn, cap in images)

    page = (PAGE.replace("__TITLE__", html.escape(draft["title"]))
            .replace("__STAMP__", html.escape(stamp))
            .replace("__PLATFORM__", platform)
            .replace("__TAGS__", html.escape(draft["tags"]))
            .replace("__CATEGORY__", html.escape(draft["category"] or "오늘의 브리핑"))
            .replace("__SOURCES__", html.escape(draft["sources"]))
            .replace("__IMAGES__", imgs_html)
            .replace("__BODY__", body))
    (out_dir / "index.html").write_text(page, encoding="utf-8")
    write_index(out_dir.parent)
    return out_dir / "index.html"


def write_index(kit_root: Path):
    """site/kit/index.html — 지금까지 만든 키트 목록 (최신순)"""
    items = []
    for d in sorted((p for p in kit_root.iterdir() if (p / "index.html").exists()), reverse=True):
        m = re.search(r"<title>발행 키트 · (.*?)</title>", (d / "index.html").read_text(encoding="utf-8"))
        items.append(f'<li><a href="{d.name}/">{d.name}</a> — {m.group(1) if m else ""}</li>')
    (kit_root / "index.html").write_text(
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow">'
        '<title>발행 키트 목록</title><style>body{font:16px/1.8 system-ui,"Malgun Gothic",sans-serif;'
        'max-width:760px;margin:0 auto;padding:20px 16px;color:#1F2937}a{color:#13294B;font-weight:600}</style>'
        f'</head><body><h1>발행 키트 목록</h1><ul>{"".join(items[:200])}</ul></body></html>', encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--naver", required=True, help="naver/<stamp>.txt")
    ap.add_argument("--visuals", help="기본값: 같은 이름의 .visuals.json")
    ap.add_argument("--out", help="기본값: site/kit/<stamp>")
    args = ap.parse_args()
    naver = Path(args.naver)
    out = Path(args.out) if args.out else ROOT / "site" / "kit" / naver.stem
    page = build(naver, out, Path(args.visuals) if args.visuals else None)
    print(f"[kit] 생성 완료: {page}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
