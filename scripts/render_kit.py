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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, load_yaml  # noqa: E402

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

# ── 색·글꼴 ────────────────────────────────────────────────
NAVY, INK, MUTED, LINE, PAPER = "#13294B", "#1F2937", "#6B7280", "#E5E7EB", "#FFFFFF"
ACCENT = "#E8A33D"
SERIES = ["#1F4E8C", "#E8A33D", "#2F9E7A", "#C2410C", "#7C3AED"]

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


def setup_matplotlib():
    reg = font_path("regular")
    font_manager.fontManager.addfont(reg)
    font_manager.fontManager.addfont(font_path("bold"))
    name = font_manager.FontProperties(fname=reg).get_name()
    plt.rcParams.update({"font.family": name, "axes.unicode_minus": False})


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
    return {"title": get("제목"), "tags": get("태그"), "category": get("카테고리"),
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


def make_outro(out: Path, platform: str, brand: str, tagline: str):
    """글 맨 끝 배너 (1080x360): 브랜드 · 발행 시간 · 이웃추가/구독 유도. 유튜브 채널과 같은 남색·노랑 계열."""
    W, H = 1080, 360
    img = Image.new("RGB", (W, H), "#0F1A33")
    d = ImageDraw.Draw(img)
    for y in range(H):  # 위→아래 살짝 밝아지는 남색
        t = y / H
        d.line([(0, y), (W, y)], fill=(int(15 + 6 * t), int(26 + 10 * t), int(51 + 18 * t)))
    bold, reg = font_path("bold"), font_path("regular")
    x = 70  # 왼쪽 캔들 장식 (유튜브 「오늘의 시황」과 같은 모양)
    for i, (h, up) in enumerate([(40, 1), (24, 0), (64, 1), (30, 0), (84, 1)]):
        c = "#FF5A5A" if up else "#4C8DFF"
        cx = x + i * 34
        d.line([(cx + 9, 210 - h - 14), (cx + 9, 218)], fill=c, width=3)
        d.rectangle((cx, 210 - h, cx + 18, 210), fill=c)
    d.text((270, 70), brand, font=ImageFont.truetype(bold, 64), fill="#FFFFFF")
    d.text((272, 160), tagline, font=ImageFont.truetype(reg, 30), fill="#C9D3E3")
    cta = "이웃추가하고 매일 받아보세요" if platform == "naver" else "구독하고 매일 받아보세요"
    f_cta = ImageFont.truetype(bold, 34)
    cw = d.textlength(cta, font=f_cta)
    d.rounded_rectangle((270, 236, 270 + cw + 56, 236 + 70), radius=35, fill="#F5C542")
    d.text((298, 250), cta, font=f_cta, fill="#0F1A33")
    img.save(out, optimize=True)


def make_chart(out: Path, spec: dict):
    labels = [str(x) for x in spec["labels"]]
    series = spec["series"]
    kind = spec.get("type", "bar")
    unit = spec.get("unit", "")
    fig, ax = plt.subplots(figsize=(10.8, 6.75), dpi=100)
    fig.patch.set_facecolor(PAPER)

    def fmt(v):
        return f"{v:,.2f}".rstrip("0").rstrip(".") + unit

    if kind == "line":
        for i, s in enumerate(series):
            c = SERIES[i % len(SERIES)]
            ax.plot(labels, s["values"], marker="o", lw=3, color=c, label=s.get("name", ""))
            ax.annotate(fmt(s["values"][-1]), (labels[-1], s["values"][-1]), textcoords="offset points",
                        xytext=(0, 12), ha="center", fontsize=14, color=c, fontweight="bold")
    elif kind == "hbar":
        vals = series[0]["values"]
        bars = ax.barh(labels[::-1], vals[::-1], height=0.6,
                       color=[SERIES[0] if v >= 0 else SERIES[3] for v in vals[::-1]])
        for b, v in zip(bars, vals[::-1]):
            ax.text(b.get_width(), b.get_y() + b.get_height() / 2, (" " + fmt(v)) if v >= 0 else (fmt(v) + " "),
                    va="center", ha="left" if v >= 0 else "right", fontsize=14)
        if min(vals) < 0:
            lo, hi = ax.get_xlim()
            ax.set_xlim(lo - (hi - lo) * 0.08, hi)
            ax.axvline(0, color=INK, lw=1)
    else:  # bar (여러 계열이면 묶음 막대)
        n = len(series)
        w = 0.8 / n
        for i, s in enumerate(series):
            xs = [j + (i - (n - 1) / 2) * w for j in range(len(labels))]
            bars = ax.bar(xs, s["values"], width=w * 0.9, color=SERIES[i % len(SERIES)], label=s.get("name", ""))
            for b, v in zip(bars, s["values"]):
                ax.text(b.get_x() + b.get_width() / 2, b.get_height(), fmt(v), ha="center", va="bottom", fontsize=13)
        ax.set_xticks(range(len(labels)), labels)

    ax.set_title(spec["title"], fontsize=22, fontweight="bold", color=INK, loc="left", pad=18)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(LINE)
    ax.spines["bottom"].set_color(LINE)
    ax.tick_params(labelsize=13, colors=INK)
    ax.grid(axis="x" if kind == "hbar" else "y", color=LINE, lw=1)
    ax.set_axisbelow(True)
    if len(series) > 1 or (kind == "line" and series[0].get("name")):
        ax.legend(frameon=False, fontsize=13)
    note = spec.get("note", "")
    if note:
        fig.text(0.01, 0.01, note, fontsize=11, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(out)
    plt.close(fig)


def make_table_png(out: Path, spec: dict):
    headers, rows = spec["headers"], spec["rows"]
    row_h = 0.42  # 한 줄 높이(인치). 표가 그림을 꽉 채우게 해서 위아래 빈 공간을 없앤다
    top, bottom = 0.75, 0.45
    h = top + bottom + row_h * (len(rows) + 1)
    fig = plt.figure(figsize=(10.8, h), dpi=100)
    ax = fig.add_axes((0.015, bottom / h, 0.97, row_h * (len(rows) + 1) / h))
    ax.axis("off")
    fig.text(0.015, 1 - 0.45 / h, spec["title"], fontsize=20, fontweight="bold", color=INK, va="center")
    # 열 너비는 글자 길이에 맞춰 나눈다 (한글은 2칸으로 계산) — 긴 상품명이 칸을 넘지 않게
    def w(s):
        return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(s)) + 2
    widths = [max([w(headers[j])] + [w(r[j]) for r in rows]) for j in range(len(headers))]
    total = sum(widths)
    t = ax.table(cellText=[[str(c) for c in r] for r in rows], colLabels=headers, cellLoc="center",
                 colWidths=[x / total for x in widths], bbox=(0, 0, 1, 1))
    t.auto_set_font_size(False)
    t.set_fontsize(14 if total <= 70 else max(10, int(14 * 70 / total)))
    for (r, _c), cell in t.get_celld().items():
        cell.set_edgecolor(LINE)
        if r == 0:
            cell.set_facecolor(NAVY)
            cell.set_text_props(color=PAPER, fontweight="bold")
        elif r % 2 == 0:
            cell.set_facecolor("#F5F7FA")
    if spec.get("note"):
        fig.text(0.015, 0.18 / h, spec["note"], fontsize=11, color=MUTED, va="center")
    fig.savefig(out)
    plt.close(fig)


# ── 붙여넣기용 HTML ────────────────────────────────────────
P_STYLE = "font-size:16px;line-height:1.8;margin:0 0 16px;"
H_STYLE = "font-size:19px;font-weight:bold;margin:28px 0 12px;"
TH = "border:1px solid #CBD5E1;background:#13294B;color:#fff;padding:8px 12px;font-weight:bold;"
TD = "border:1px solid #CBD5E1;padding:8px 12px;text-align:center;"


def html_table(spec: dict, ph: str = "") -> str:
    # 티스토리·네이버 에디터는 붙여넣을 때 CSS(style)를 상당 부분 지운다(실측: th 배경·td 여백 사라짐).
    # 그래서 HTML 속성(bgcolor·cellpadding·border)과 <b>·<font> 도 함께 넣어, CSS가 지워져도 머리글·줄무늬가 남게 한다.
    head = "".join(f'<th style="{TH}" bgcolor="#13294B"><font color="#ffffff"><b>{html.escape(str(h))}</b></font></th>'
                   for h in spec["headers"])
    rows = []
    for i, r in enumerate(spec["rows"]):
        bg = ' bgcolor="#F5F7FA"' if i % 2 else ""
        rows.append(f"<tr{bg}>" + "".join(f'<td style="{TD}"{bg} align="center">{html.escape(str(c))}</td>' for c in r)
                    + "</tr>")
    note = f'<p style="font-size:13px;color:#6B7280;margin:6px 0 20px;">{html.escape(spec.get("note", ""))}</p>'
    return (f'<p style="{P_STYLE}"><b>📊 {html.escape(spec["title"])}</b></p>'
            f'<table data-ph="{html.escape(ph)}" border="1" cellpadding="8" cellspacing="0" width="100%" '
            f'style="border-collapse:collapse;width:100%;margin:0 0 4px;"><thead><tr>{head}</tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table>{note}")


def img_tag(src: str, alt: str, ph: str = "") -> str:
    return (f'<p style="text-align:center;margin:0 0 20px;"><img src="{src}" alt="{html.escape(alt)}" '
            f'data-ph="{html.escape(ph or alt)}" style="max-width:100%;"></p>')


def inline(text: str) -> str:
    """**굵게** → <b>, 나머지는 그대로 escape"""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text))


QUOTE_STYLE = ("margin:0 0 22px;padding:14px 18px;border-left:4px solid #E8A33D;background:#FFF8EC;"
               "font-size:16px;line-height:1.8;")


def body_html(body: str, assets: dict) -> tuple[str, set]:
    used, out = set(), []
    for para in re.split(r"\n\s*\n", body.strip()):
        line = para.strip()
        lines = [x.strip() for x in line.splitlines() if x.strip()]
        m = re.fullmatch(r"\[(대표이미지|표\d+|그래프\d+)\]", line)
        if m and m.group(1) in assets:
            used.add(m.group(1))
            out.append(assets[m.group(1)])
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
.bar button{flex:1 1 auto;padding:12px 10px;font-size:15px}.bar .main{flex:2 1 220px;background:#E8A33D;color:#13294B}
#post{background:#fff;border:1px dashed #94A3B8;border-radius:8px;padding:18px;margin-top:10px}
.imgs{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}
.imgs figure{margin:0;border:1px solid var(--line);border-radius:10px;padding:8px;background:#fff}
.imgs img{width:100%;display:block;border-radius:6px}.imgs figcaption{font-size:13px;margin:6px 0}
pre{white-space:pre-wrap;font:13px/1.6 ui-monospace,Consolas,monospace;margin:0}
</style></head><body><div class="wrap">
<h1>__TITLE__</h1>
<p class="sub">__STAMP__ 발행 키트 · 이 페이지는 검색에 노출되지 않습니다.</p>

<div class="bar">
<button data-copy-text="t">① 제목</button>
<button id="copyAll" class="main">② 본문 한 번에 (그림·표·출처)</button>
<button data-copy-text="tags">③ 태그</button>
</div>
<div class="card"><ol class="steps">
<li>글쓰기 화면에서 <b>① 제목</b> → 제목 칸, <b>② 본문 한 번에</b> → 본문 칸, <b>③ 태그</b> → 태그 칸에 붙여넣기.</li>
<li>카테고리를 <b>__CATEGORY__</b> 로 고르고, 첫 문단에 내 생각 한두 줄을 더한 뒤 발행.</li>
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
document.getElementById('copyPlain').addEventListener('click',async e=>{
  // 그림 자리는 [그래프1] 같은 표시로 남겨 휴대폰에서 사진을 넣을 위치를 알 수 있게 한다
  const clone=document.getElementById('post').cloneNode(true);
  clone.querySelectorAll('img').forEach(i=>i.replaceWith('['+(i.dataset.ph||i.alt)+']'));
  clone.querySelectorAll('table').forEach(t=>t.replaceWith('['+(t.dataset.ph||'표')+']'));
  const txt=[...clone.childNodes].map(n=>(n.textContent||'').trim()).filter(Boolean).join('\\n\\n');
  try{await navigator.clipboard.writeText(txt);flash(e.target,'복사됨')}catch(err){const ta=document.createElement('textarea');ta.value=txt;document.body.appendChild(ta);ta.select();document.execCommand('copy');ta.remove();flash(e.target,'복사됨')}
});
document.querySelectorAll('[data-copy-img]').forEach(b=>b.addEventListener('click',async()=>{
  try{const blob=await (await fetch(b.dataset.copyImg)).blob();
    await navigator.clipboard.write([new ClipboardItem({[blob.type]:blob})]);flash(b,'복사됨')}
  catch(e){flash(b,'저장 버튼을 쓰세요')}
}));
</script></body></html>
"""


def build(naver_path: Path, out_dir: Path, visuals_path: Path | None = None) -> Path:
    setup_matplotlib()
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
        assets[key] = html_table(spec, key)

    body, used = body_html(draft["body"], assets)
    if "대표이미지" not in used:
        body = assets["대표이미지"] + "\n" + body
    for key, frag in assets.items():  # 본문에 자리표시가 없던 그래프·표는 맨 끝에 붙임
        if key not in used and key != "대표이미지":
            body += "\n" + frag
    # 본문 끝: 출처 + 이웃추가/구독 배너 → [본문 한 번에 복사] 한 번으로 모두 붙게
    body += "\n" + sources_html(draft["sources"])
    make_outro(out_dir / "outro.png", platform, brand, bcfg.get("tagline", ""))
    images.append(("outro.png", "글 끝 배너"))
    body += "\n" + img_tag("outro.png", f"{brand} 구독 안내", "글끝배너")
    if bcfg.get("youtube"):
        body += (f'\n<p style="{P_STYLE}text-align:center;font-size:14px;color:#6B7280;">'
                 f'1분 시황 쇼츠 ▶ <a href="{html.escape(bcfg["youtube"])}">유튜브 「오늘의 시황」</a></p>')

    imgs_html = "".join(
        f'<figure><img src="{fn}" alt="{html.escape(cap)}"><figcaption>{html.escape(cap)}</figcaption>'
        f'<div class="row"><button data-copy-img="{fn}">복사</button>'
        f'<a class="btn ghost" href="{fn}" download>저장</a></div></figure>'
        for fn, cap in images)

    page = (PAGE.replace("__TITLE__", html.escape(draft["title"]))
            .replace("__STAMP__", html.escape(stamp))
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
