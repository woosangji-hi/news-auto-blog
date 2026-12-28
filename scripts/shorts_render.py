#!/usr/bin/env python3
"""대본 + 음성 + 시세 → 세로 쇼츠 영상(1080x1920 MP4).

  python scripts/shorts_render.py --dir data/shorts/<stamp>

입력 (같은 폴더): data.json, script.json, audio/scene-XX.wav
출력: video.mp4, cover.png, frames/scene-XX.png (장면별 완성 화면 — 확인용)

디자인 기준: '쇼츠 37편 디자인 편집안'(2026-12-17)
- 한 화면에 가장 큰 숫자는 하나. 제목 100~120px 두 줄, 큰 숫자 180~290px, 자막 44~52px 두 줄
- 왼쪽 90px·오른쪽 150px 여백, 아래 20%(y 1,536 아래)는 앱 버튼 자리라 핵심 정보를 두지 않는다
- 막대는 같은 눈금으로 0.6초 동안 늘어나고, 숫자는 처음부터 최종값. 장면 전환 0.2초
- 상승 빨강(+), 하락 파랑(-): 색과 부호를 함께 쓴다. 회차마다 강조색이 다르다 (config 의 accent)
글꼴: 한글 Noto Sans KR, 숫자 Inter, 날짜 DM Mono (없으면 나눔고딕으로 대신)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import subprocess
import sys
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, load_yaml  # noqa: E402
from shorts_calc import diff_pp, ratio, rounded, signed_pct  # noqa: E402

W, H = 1080, 1920
L, R = 90, 930                       # 본문 좌우 경계
BG = (8, 17, 37)
WHITE, GREY, DIM = (247, 250, 255), (168, 182, 208), (96, 112, 144)
UP, DOWN, FLAT = (255, 120, 122), (105, 173, 255), (190, 200, 218)
LINE, TRACK, PANEL = (40, 56, 90), (27, 43, 74), (17, 31, 60)
GROW, FADE = 0.6, 0.2                # 막대가 늘어나는 시간, 장면 전환 시간(초)
RATE = 24000
WEEKDAY = "월화수목금토일"
NANUM = {True: [ROOT / "fonts" / "NanumGothic-Bold.ttf", Path("/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"),
                Path("C:/Windows/Fonts/malgunbd.ttf")],
         False: [ROOT / "fonts" / "NanumGothic-Regular.ttf", Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
                 Path("C:/Windows/Fonts/malgun.ttf")]}
_fonts: dict = {}


# ── 글꼴 ───────────────────────────────────────────────
def _load(kind: str, size: int, bold: bool) -> ImageFont.FreeTypeFont:
    k = (kind, size, bold)
    if k in _fonts:
        return _fonts[k]
    f = None
    try:
        if kind == "ko":
            f = ImageFont.truetype(str(ROOT / "fonts" / "NotoSansKR.ttf"), size)
            f.set_variation_by_axes([700 if bold else 400])
        elif kind == "num":
            f = ImageFont.truetype(str(ROOT / "fonts" / "Inter.ttf"), size)
            f.set_variation_by_axes([32, 700 if bold else 500])
        else:
            f = ImageFont.truetype(str(ROOT / "fonts" / "DMMono-Regular.ttf"), size)
    except OSError:                  # 글꼴 내려받기가 실패한 날에도 영상은 나오게
        path = next((p for p in NANUM[bold] if p.exists()), None)
        if not path:
            raise SystemExit("한글 글꼴을 찾지 못했습니다 (fonts/NotoSansKR.ttf 또는 NanumGothic-*.ttf)")
        f = ImageFont.truetype(str(path), size)
    _fonts[k] = f
    return f


def ko(size: int, bold: bool = True):
    return _load("ko", size, bold)


def num(size: int):
    return _load("num", size, True)


def mono(size: int):
    return _load("mono", size, False)


def ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


# ── 그리기 도우미 ───────────────────────────────────────
def tw(d, s: str, f) -> float:
    return d.textlength(s, font=f)


def fit(d, s: str, make, size: int, max_w: float, min_size: int):
    """폭에 맞을 때까지 글자를 줄인다."""
    while size > min_size and tw(d, s, make(size)) > max_w:
        size -= 2
    return make(size)


def wrap(d, text: str, f, max_w: int) -> list[str]:
    """한국어는 어절 단위로, 너무 긴 어절은 글자 단위로 줄바꿈."""
    lines, cur = [], ""
    for word in text.split():
        cand = (cur + " " + word).strip()
        if tw(d, cand, f) <= max_w:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        cur = word
        while tw(d, cur, f) > max_w:
            i = len(cur)
            while i > 1 and tw(d, cur[:i], f) > max_w:
                i -= 1
            lines.append(cur[:i])
            cur = cur[i:]
    if cur:
        lines.append(cur)
    return lines


def balance(d, text: str, f, max_w: int) -> list[str]:
    """제목 두 줄: 두 줄 길이가 비슷하게 나눈다 (한 글자만 다음 줄로 떨어지지 않게)."""
    if "\n" in text:
        return [x.strip() for x in text.split("\n") if x.strip()]
    if tw(d, text, f) <= max_w * 0.72:
        return [text]
    words = text.split()
    best = None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        m = max(tw(d, a, f), tw(d, b, f))
        if best is None or m < best[0]:
            best = (m, [a, b])
    return best[1] if best else [text]


def mix(a, b, t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def ease(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def color_of(q: dict):
    v = rounded(q) if q["unit"] != "%" else q["change"]
    return UP if v > 0 else DOWN if v < 0 else FLAT


def background() -> Image.Image:
    """짙은 남색 + 오른쪽 위 은은한 빛과 사선 무늬."""
    small = Image.new("RGB", (54, 96))
    px = small.load()
    for y in range(96):
        for x in range(54):
            glow = max(0.0, 1 - math.hypot((x - 46) / 46, (y - 34) / 52))
            fade = max(0.0, (y - 60) / 36)
            c = mix(BG, (18, 38, 84), glow * 0.75)
            px[x, y] = mix(c, (3, 8, 20), fade * 0.8)
    img = small.resize((W, H), Image.BICUBIC)
    d = ImageDraw.Draw(img)
    for i in range(9):
        x = 760 + i * 42
        d.line([(x, 0), (x + 260, 260)], fill=(19, 36, 72), width=2)
    return img


def hbar(img: Image.Image, x0: float, x1: float, y: int, h: int, color, rev: bool = False) -> None:
    """살짝 어두운 색에서 본색으로 가는 막대 (끝으로 갈수록 선명). rev=True 면 왼쪽 끝이 선명."""
    x0, x1 = int(round(x0)), int(round(x1))
    w = x1 - x0
    if w < 2:
        return
    dark = mix(BG, color, 0.62)
    strip = Image.new("RGB", (2, 1))
    strip.putpixel((0, 0), color if rev else dark)
    strip.putpixel((1, 0), dark if rev else color)
    grad = strip.resize((w, h), Image.BILINEAR)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=6, fill=255)
    img.paste(grad, (x0, y), mask)


# ── 공통 틀: 머리글·자막·진행선 ──────────────────────────
class Ctx:
    def __init__(self, data: dict, script: dict, cfg: dict):
        self.data, self.script, self.cfg = data, script, cfg
        self.slot = cfg["slots"][data["slot"]]
        self.accent = tuple(int(self.slot.get("accent", "#CDFA5E")[i:i + 2], 16) for i in (1, 3, 5))
        self.q = {x["key"]: x for x in data["quotes"]}
        self.ev = {e["key"]: e for e in data.get("events", [])}
        self.labels = {x["key"]: x for x in script.get("event_labels", [])}
        self.hook = script.get("hook") or {}
        self.now = dt.datetime.fromisoformat(data["fetched_at"])
        self.bg = background()

    def basis(self) -> str:
        if self.data.get("topic"):
            return "알아 두면 쉬운 증시"
        mode = self.slot.get("data_mode")
        if mode == "live":
            return f"{self.now:%H:%M} 기준 · 전일 종가 대비"
        if mode == "weekly":
            return "한국 시간"
        d = next((q["date"] for q in self.data["quotes"] if q["group"] == "index"), "")
        return f"{int(d[5:7])}/{int(d[8:10])} 종가 · 전일 대비" if d else "전일 대비"

    def date_text(self) -> str:
        if self.slot.get("data_mode") == "weekly":
            mon = self.now.date() - dt.timedelta(days=self.now.weekday())
            fri = mon + dt.timedelta(days=4)
            return f"{mon:%m.%d} - {fri:%m.%d}"
        return f"{self.now:%m.%d}"


def draw_frame(img: Image.Image, c: Ctx, s: dict) -> None:
    d = ImageDraw.Draw(img)
    for i, h in enumerate((20, 34, 48)):          # 채널 표시: 커지는 막대 세 개
        x = L + i * 19
        d.polygon([(x, 180), (x + 7, 180 - h), (x + 19, 180 - h), (x + 12, 180)], fill=c.accent)
    d.text((L + 84, 158), c.cfg["video"].get("brand", "오늘의 시황"), font=ko(42), fill=WHITE, anchor="lm")
    d.text((R, 160), c.date_text(), font=mono(36), fill=GREY, anchor="rm")
    d.line([(L, 222), (R, 222)], fill=LINE, width=2)
    tag = c.slot.get("tag", c.data["title"])
    f = ko(34)
    w = tw(d, tag, f) + 44
    d.rounded_rectangle([L, 258, L + w, 322], radius=10, fill=c.accent)
    d.text((L + 22, 289), tag, font=f, fill=(8, 17, 37), anchor="lm")
    d.text((L + w + 26, 289), c.basis(), font=ko(32, False), fill=GREY, anchor="lm")
    # 자막 두 줄: 윗줄 사실(굵게), 아랫줄 뜻풀이
    if s.get("sub1"):
        d.text((L, 1382), s["sub1"], font=fit(d, s["sub1"], ko, 52, R - L, 36), fill=WHITE, anchor="lm")
    if s.get("sub2"):
        d.text((L, 1456), s["sub2"], font=fit(d, s["sub2"], lambda z: ko(z, False), 46, R - L, 34), fill=GREY, anchor="lm")
    note = (f"시세: {c.data['quote_source']} · " if c.data.get("quote_source") else "") + "투자 권유가 아닌 정보 제공용"
    d.text((L, 1584), note, font=fit(d, note, lambda z: ko(z, False), 26, R - L, 18), fill=DIM, anchor="lm")


def draw_progress(d, c: Ctx, idx: int, n: int, frac: float) -> None:
    gap = 14
    w = (R - L - gap * (n - 1)) / n
    for i in range(n):
        x = L + i * (w + gap)
        d.rectangle([x, 1530, x + w, 1536], fill=LINE)
        p = 1.0 if i < idx else frac if i == idx else 0.0
        if p > 0:
            d.rectangle([x, 1530, x + w * p, 1536], fill=c.accent)


def draw_title(d, text: str, size: int = 104, y: int = 420) -> int:
    """왼쪽 정렬 제목 최대 두 줄. 다음 요소가 시작할 y 를 돌려준다."""
    while True:
        lines = balance(d, text, ko(size), R - L)[:2]
        if size <= 64 or all(tw(d, ln, ko(size)) <= R - L for ln in lines):
            break
        size -= 4
    for i, ln in enumerate(lines):
        d.text((L, y + i * int(size * 1.28)), ln, font=ko(size), fill=WHITE, anchor="lm")
    return y + int((len(lines) - 0.4) * size * 1.28)


def draw_figure(d, x: float, base: int, number: str, unit: str, size: int, color, max_w: float) -> float:
    """큰 숫자 + 단위를 한 덩어리로 (글자 밑선 base). 오른쪽 끝 x 를 돌려준다."""
    def width(z):
        return tw(d, number, num(z)) + (tw(d, unit, ko(int(z * 0.62))) + z * 0.06 if unit else 0)
    while size > 110 and width(size) > max_w:
        size -= 6
    d.text((x, base), number, font=num(size), fill=color, anchor="ls")
    x += tw(d, number, num(size))
    if unit:
        x += size * 0.06
        d.text((x, base), unit, font=ko(int(size * 0.62)), fill=color, anchor="ls")
        x += tw(d, unit, ko(int(size * 0.62)))
    return x


# ── 장면들: (정지 그림, 움직이는 그림, 움직임이 끝나는 초) ──
def hook_ratio(c: Ctx) -> tuple[dict, dict, str] | None:
    h = c.hook
    if h.get("style") == "ratio" and h.get("key") in c.q and h.get("base_key") in c.q:
        r = ratio(c.q[h["key"]], c.q[h["base_key"]])
        if r:
            return c.q[h["key"]], c.q[h["base_key"]], r[0]
    return None


def board_quotes(c: Ctx, skip: set) -> list[dict]:
    """첫 화면 아래 시세판: 지수 먼저(설정 순서), 이어서 많이 움직인 종목. 최대 5줄."""
    qs = [q for q in c.data["quotes"] if q["group"] != "macro" and q["key"] not in skip]
    idx = [q for q in qs if q["group"] == "index"]
    stk = sorted((q for q in qs if q["group"] != "index"), key=lambda x: -abs(x["change_pct"]))
    return (idx[:3] + stk)[:5]


def scene_hero(img, c: Ctx, s: dict):
    """첫 화면: 주인공 종목 숫자 + 그날 주요 지수·종목 시세판 (한눈에 보는 정보를 먼저)."""
    d = ImageDraw.Draw(img)
    rt = hook_ratio(c)
    q = rt[0] if rt else c.q.get(c.hook.get("key", ""))
    if not q:
        draw_title(d, s["headline"], 112)
        return None, 0
    if rt:
        a, b, r = rt
        line1 = f"{a['name']} {'상승률' if rounded(a) > 0 else '하락률'}"
        d.text((L, 420), line1, font=fit(d, line1, ko, 96, R - L, 64), fill=WHITE, anchor="lm")
        line2 = f"{b['name']}의"
        f2 = fit(d, line2, ko, 80, 400, 52)
        d.text((L, 650), line2, font=f2, fill=WHITE, anchor="ls")
        x = L + tw(d, line2, f2) + 30
        draw_figure(d, x, 660, r, "배", 220, c.accent, R - x)
        top = 740
    else:
        d.text((L, 420), q["name"], font=fit(d, q["name"], ko, 100, R - L, 66), fill=WHITE, anchor="lm")
        draw_figure(d, L - 6, 660, signed_pct(q), "", 230, color_of(q), R - L)
        top = 740
        if c.script.get("cover_text"):
            t = c.script["cover_text"]
            d.text((L, 735), t, font=fit(d, t, ko, 64, R - L, 46), fill=WHITE, anchor="lm")
            top = 810
    rows = board_quotes(c, {q["key"]} | ({rt[1]["key"]} if rt else set()))
    rows = rows[: max(2, int((1300 - top) // 96))]
    row = 96
    vmax = max([abs(float(rounded(x))) for x in rows] + [0.1])
    for i, x in enumerate(rows):
        y = top + i * row
        d.line([(L, y), (R, y)], fill=LINE, width=2)
        d.text((L, y + 42), x["name"], font=fit(d, x["name"], ko, 46, 420, 34), fill=WHITE, anchor="lm")
        d.text((R, y + 42), signed_pct(x), font=num(54), fill=color_of(x), anchor="rm")
    bx0, bx1 = L + 430, R - 210

    def anim(im, t):                # 시세판 막대가 0.6초 동안 자란다 (같은 눈금)
        g = ease(t / GROW)
        for i, x in enumerate(rows):
            v = abs(float(rounded(x)))
            if v:
                hbar(im, bx0, bx0 + (bx1 - bx0) * v / vmax * g, top + i * row + 32, 20, color_of(x))
    return anim, GROW


def scene_compare(img, c: Ctx, s: dict, prev: dict | None):
    """두 대상을 같은 눈금으로. 방향이 다르면 0 기준 양쪽 막대로 그린다."""
    qs = [c.q[k] for k in s["keys"] if k in c.q][:2]
    if len(qs) < 2 or rounded(qs[0]) * rounded(qs[1]) < 0:
        return scene_bars(img, c, s, prev)
    d = ImageDraw.Draw(img)
    draw_title(d, s["headline"])
    top = max(abs(rounded(q)) for q in qs) or 1
    ys = (716, 944)
    for q, y in zip(qs, ys):
        d.text((L, y), q["name"], font=fit(d, q["name"], ko, 54, 480, 40), fill=WHITE, anchor="lm")
        d.text((R, y), signed_pct(q), font=num(82), fill=color_of(q), anchor="rm")
        d.rounded_rectangle([L, y + 58, R, y + 112], radius=6, fill=TRACK)
    a, b = qs
    big, small = (a, b) if abs(rounded(a)) >= abs(rounded(b)) else (b, a)
    r = ratio(big, small)
    if r:
        chip = f"{abs(rounded(big))} ÷ {abs(rounded(small))} {'=' if r[1] else '≈'} {r[0]}배"
    else:
        chip = f"두 등락률의 차이 {diff_pp(a, b)}%p"
    keep = set(prev["keys"][:1]) & set(s["keys"][:1]) if prev and prev["visual"] == "compare" else set()

    def anim(im, t):
        for q, y in zip(qs, ys):
            g = 1.0 if q["key"] in keep else ease(t / GROW)
            w = float(abs(rounded(q)) / top) * (R - L) * g
            neg = rounded(q) < 0      # 하락은 오른쪽 끝에서 왼쪽으로
            hbar(im, R - w if neg else L, R if neg else L + w, y + 58, 55, color_of(q), rev=neg)
        if t >= GROW:
            dd = ImageDraw.Draw(im)
            dd.rounded_rectangle([L, 1124, R, 1212], radius=10, fill=mix(BG, c.accent, 0.13))
            dd.ellipse([L + 28, 1161, L + 42, 1175], fill=c.accent)
            dd.text((L + 62, 1167), chip, font=ko(48), fill=c.accent, anchor="lm")
    return anim, GROW


def scene_bars(img, c: Ctx, s: dict, prev: dict | None = None):
    """0 을 기준으로 상승은 오른쪽, 하락은 왼쪽. 최대 네 줄, 숫자는 오른쪽 끝 맞춤."""
    qs = [c.q[k] for k in s["keys"] if k in c.q][:4]
    d = ImageDraw.Draw(img)
    draw_title(d, s["headline"])
    if not qs:
        return None, 0
    vals = [float(rounded(q)) for q in qs]
    neg, pos = max([-v for v in vals if v < 0] or [0]), max([v for v in vals if v > 0] or [0])
    scale = (R - L) / ((neg + pos) or 1)
    zero = L + neg * scale
    if pos == 0 and neg == 0:
        zero = (L + R) / 2
    row = min(190, 620 // len(qs))
    y0 = 690 + (620 - row * len(qs)) // 2
    for i, q in enumerate(qs):
        y = y0 + i * row
        d.text((L, y + 28), q["name"], font=fit(d, q["name"], ko, 50, 520, 38), fill=WHITE, anchor="lm")
        d.text((R, y + 28), signed_pct(q), font=num(64), fill=color_of(q), anchor="rm")
        d.line([(L, y + 92), (R, y + 92)], fill=LINE, width=2)

    def anim(im, t):
        g, dd = ease(t / GROW), ImageDraw.Draw(im)
        for i, (q, v) in enumerate(zip(qs, vals)):
            y, x = y0 + i * row, zero + v * scale * g
            hbar(im, min(zero, x), max(zero, x), y + 78, 28, color_of(q), rev=v < 0)
            dd.line([(zero, y + 68), (zero, y + 116)], fill=DIM, width=3)
            if v == 0:
                dd.ellipse([zero - 9, y + 83, zero + 9, y + 101], fill=FLAT)
    return anim, GROW


def publisher(h: dict) -> str:
    """보도 매체 이름. 구글뉴스는 제목 끝 ' - 매체명' 에서 꺼낸다."""
    if h["source"].startswith("구글뉴스") and " - " in h["title"]:
        return h["title"].rsplit(" - ", 1)[1].strip()
    return h["source"].split()[0]


def scene_news(img, c: Ctx, s: dict):
    """보도 내용 1~2개를 매체 이름·보도 시각과 함께."""
    d = ImageDraw.Draw(img)
    draw_title(d, s["headline"])
    pts = [p for p in s.get("points", []) if p.get("text")][:2]
    heads = c.data["headlines"]
    h_card = 290
    y = 690 + (620 - (h_card + 30) * len(pts) + 30) // 2
    for p in pts:
        d.rounded_rectangle([L, y, R, y + h_card], radius=16, fill=PANEL)
        d.rounded_rectangle([L, y, L + 10, y + h_card], radius=5, fill=c.accent)
        size = 60
        while size > 44 and len(wrap(d, p["text"], ko(size), R - L - 90)) > 2:
            size -= 2
        lines = wrap(d, p["text"], ko(size), R - L - 90)[:2]
        ty = y + (98 if len(lines) == 2 else 124) - (size * 0.62 if len(lines) == 2 else 0) + 10
        for i, ln in enumerate(lines):
            d.text((L + 48, ty + i * size * 1.3), ln, font=ko(size), fill=WHITE, anchor="lm")
        i = p.get("source_id", 0)
        if 1 <= i <= len(heads):
            src = f"{publisher(heads[i - 1])} · {heads[i - 1]['time']} 보도"
            d.text((L + 48, y + h_card - 50), src, font=fit(d, src, lambda z: ko(z, False), 36, R - L - 90, 26),
                   fill=GREY, anchor="lm")
        y += h_card + 30
    return None, 0


def event_time(e: dict) -> str:
    """'12/10(목) 밤 10:30' → '목요일 밤 10시 30분'"""
    m = re.match(r"(\d+/\d+)\((.)\)\s*(.*)", e["kst_text"])
    if not m:
        return e["kst_text"]
    when = re.sub(r"(\d{1,2}):(\d{2})", lambda x: f"{x.group(1)}시" + ("" if x.group(2) == "00" else f" {int(x.group(2))}분"),
                  m.group(3))
    if "미정" in when:
        when = "(미국 날짜)" if "미국" in when else ""
    return f"{m.group(2)}요일 {when}".strip()


def scene_schedule(img, c: Ctx, s: dict):
    """한 화면에 일정 두 가지: 요일·한국 시각 / 일정 이름 / 무엇을 보는지."""
    d = ImageDraw.Draw(img)
    draw_title(d, s["headline"])
    evs = [c.ev[k] for k in s["keys"] if k in c.ev][:2]
    h = 300
    y = 690 + (620 - h * len(evs)) // 2
    for e in evs:
        lab = c.labels.get(e["key"], {})
        d.line([(L, y), (R, y)], fill=LINE, width=2)
        t = event_time(e)
        d.text((L, y + 62), t, font=fit(d, t, ko, 48, R - L, 34), fill=c.accent, anchor="lm")
        name = lab.get("label") or e["name"]
        d.text((L, y + 150), name, font=fit(d, name, ko, 88, R - L, 52), fill=WHITE, anchor="lm")
        if lab.get("meaning"):
            d.text((L, y + 238), lab["meaning"], font=fit(d, lab["meaning"], lambda z: ko(z, False), 46, R - L, 34),
                   fill=GREY, anchor="lm")
        y += h
    return None, 0


def scene_answer(img, c: Ctx, s: dict):
    """마지막: 첫 질문의 답을 숫자 하나와 한 문장으로. 3~4초 멈춰 둔다."""
    d = ImageDraw.Draw(img)
    draw_title(d, s["headline"])
    qs = [c.q[k] for k in s["keys"] if k in c.q][:2]
    if not qs:
        return None, 0
    rt = hook_ratio(c)
    if rt and len(qs) == 2 and {x["key"] for x in qs} == {rt[0]["key"], rt[1]["key"]}:
        x = draw_figure(d, L - 6, 930, rt[2], "배", 280, c.accent, 520)
        a, b = rt[0], rt[1]
        col, full = color_of(a), R - (x + 60)
        hbar(img, x + 60, R, 760, 60, col)
        hbar(img, x + 60, x + 60 + full * float(rounded(b) / rounded(a)), 850, 60, col)
    elif len(qs) == 2:
        x = draw_figure(d, L - 6, 930, diff_pp(*qs), "%p", 260, c.accent, 640)
        d.text((R, 930), "차이", font=ko(64), fill=GREY, anchor="rs")
    else:
        draw_figure(d, L - 6, 930, signed_pct(qs[0]), "", 280, color_of(qs[0]), R - L)
    for i, q in enumerate(qs):
        y = 1010 + i * 132
        d.line([(L, y), (R, y)], fill=LINE, width=2)
        d.text((L, y + 66), q["name"], font=fit(d, q["name"], ko, 52, 480, 38), fill=WHITE, anchor="lm")
        d.text((R, y + 66), signed_pct(q) if len(qs) == 2 else q["last_text"], font=num(66),
               fill=color_of(q) if len(qs) == 2 else WHITE, anchor="rm")
    return None, 0


# ── 설명편 장면 ────────────────────────────────────────
def scene_ask(img, c: Ctx, s: dict):
    """첫 화면: 용어를 크게, 그 아래 질문. 물음표가 천천히 밝아졌다 어두워진다."""
    d = ImageDraw.Draw(img)
    term = c.data["topic"]["term"]
    d.text((L, 470), term, font=fit(d, term, ko, 150, R - L, 84), fill=c.accent, anchor="lm")
    y = 600
    if c.script.get("cover_text"):
        t = c.script["cover_text"]
        d.text((L, y + 10), t, font=fit(d, t, lambda z: ko(z, False), 54, R - L, 40), fill=GREY, anchor="lm")
        y += 100
    size = 88
    while size > 60 and len(balance(d, s["headline"], ko(size), R - L)) > 3:
        size -= 4
    lines = balance(d, s["headline"], ko(size), R - L)[:3]
    for i, ln in enumerate(lines):
        d.text((L, y + 60 + i * int(size * 1.3)), ln, font=ko(size), fill=WHITE, anchor="lm")
    cy = max(y + 60 + len(lines) * int(size * 1.3) + 170, 1080)

    def anim(im, t):
        g = 0.5 + 0.5 * math.cos(t * 2.2)
        dd = ImageDraw.Draw(im)
        col = mix(BG, c.accent, 0.35 + 0.45 * g)
        dd.ellipse([R - 250, cy - 120, R - 10, cy + 120], outline=col, width=10)
        dd.text((R - 130, cy + 4), "?", font=ko(170), fill=col, anchor="mm")
    return anim, math.inf


def draw_cards(img, c: Ctx, texts: list[str], top: int = 690, height: int = 620, big: bool = False):
    d = ImageDraw.Draw(img)
    texts = [x for x in texts if x][:3]
    if not texts:
        return
    gap = 28
    h_card = min(330 if big else 250, (height - gap * (len(texts) - 1)) // len(texts))
    y = top + (height - (h_card + gap) * len(texts) + gap) // 2
    for x in texts:
        d.rounded_rectangle([L, y, R, y + h_card], radius=16, fill=PANEL)
        d.rounded_rectangle([L, y, L + 10, y + h_card], radius=5, fill=c.accent)
        size = 66 if big else 56
        while size > 40 and (len(wrap(d, x, ko(size), R - L - 90)) > 2
                             or len(wrap(d, x, ko(size), R - L - 90)) * size * 1.3 > h_card - 40):
            size -= 2
        lines = wrap(d, x, ko(size), R - L - 90)[:3]
        ty = y + h_card / 2 - (len(lines) - 1) * size * 0.65
        for i, ln in enumerate(lines):
            d.text((L + 48, ty + i * size * 1.3), ln, font=ko(size), fill=WHITE, anchor="lm")
        y += h_card + gap


def scene_concept(img, c: Ctx, s: dict):
    d = ImageDraw.Draw(img)
    draw_title(d, s["headline"])
    draw_cards(img, c, [p["text"] for p in s.get("points", [])])
    return None, 0


def scene_takeaway(img, c: Ctx, s: dict):
    d = ImageDraw.Draw(img)
    draw_title(d, s["headline"])
    draw_cards(img, c, [p["text"] for p in s.get("points", [])][:1], top=720, height=520, big=True)
    term = c.data["topic"]["term"]
    d.text((L, 1290), f"#{term.replace(' ', '')}", font=ko(44, False), fill=c.accent, anchor="lm")
    return None, 0


def scene_end(img, c: Ctx, s: dict):
    """엔딩 2초: 다음 편 시각과 이름을 크게, 아래에 구독 이유."""
    d = ImageDraw.Draw(img)
    d.text((L, 560), "다음 편", font=ko(60, False), fill=GREY, anchor="lm")
    d.text((L, 700), s["headline"], font=fit(d, s["headline"], ko, 150, R - L, 90), fill=WHITE, anchor="lm")
    d.text((L, 860), s["sub1"], font=fit(d, s["sub1"], ko, 104, R - L, 70), fill=c.accent, anchor="lm")
    size = 62
    lines = balance(d, s["sub2"], ko(size), R - L - 90)[:2]
    d.rounded_rectangle([L, 1010, R, 1010 + 90 + 84 * len(lines)], radius=16, fill=PANEL)
    d.rounded_rectangle([L, 1010, L + 10, 1010 + 90 + 84 * len(lines)], radius=5, fill=c.accent)
    for i, ln in enumerate(lines):
        d.text((L + 48, 1097 + i * 84), ln, font=ko(size), fill=WHITE, anchor="lm")
    return None, 0


# ── 음성 ───────────────────────────────────────────────
def load_pcm(path: Path) -> bytes:
    """어떤 WAV 든 24kHz 모노 16bit PCM 으로 맞춘다."""
    r = subprocess.run([ffmpeg(), "-v", "error", "-i", str(path), "-ar", str(RATE), "-ac", "1", "-f", "s16le", "-"],
                       capture_output=True, check=True)
    return r.stdout


def build_scene(c: Ctx, s: dict, prev: dict | None):
    img = c.bg.copy()
    v = s["visual"]
    draw_frame(img, c, {} if v == "end" else s)
    if v == "hero":
        anim, end = scene_hero(img, c, s)
    elif v == "compare":
        anim, end = scene_compare(img, c, s, prev)
    elif v == "bars":
        anim, end = scene_bars(img, c, s, prev)
    elif v == "news":
        anim, end = scene_news(img, c, s)
    elif v == "schedule":
        anim, end = scene_schedule(img, c, s)
    elif v == "ask":
        anim, end = scene_ask(img, c, s)
    elif v == "concept":
        anim, end = scene_concept(img, c, s)
    elif v == "takeaway":
        anim, end = scene_takeaway(img, c, s)
    elif v == "end":
        anim, end = scene_end(img, c, s)
    else:
        anim, end = scene_answer(img, c, s)
    return img, anim, end


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    args = ap.parse_args()
    base = Path(args.dir)
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    data = json.loads((base / "data.json").read_text(encoding="utf-8"))
    script = json.loads((base / "script.json").read_text(encoding="utf-8"))
    c = Ctx(data, script, cfg)
    scenes, vcfg = script["scenes"], cfg["video"]
    fps, n = vcfg.get("fps", 30), len(scenes)
    frames = base / "frames"
    frames.mkdir(exist_ok=True)
    for old in frames.glob("*.png"):
        old.unlink()

    # 장면 길이: 말 + 숨 고르기, 너무 짧으면 읽을 시간만큼 늘린다. 마지막 결론은 더 오래 둔다.
    pcm, counts = b"", []
    for i in range(n):
        has_end = scenes[-1]["visual"] == "end"
        last = i == n - 1 - has_end              # 결론 장면 (엔딩이 있으면 그 앞)
        p = load_pcm(base / "audio" / f"scene-{i + 1:02d}.wav")
        sec = max(len(p) / 2 / RATE + (vcfg.get("end_hold", 1.2) if last else 0.25),
                  vcfg.get("last_scene_min", 4.0) if last else vcfg.get("scene_min", 3.2))
        if scenes[i]["visual"] == "end":         # 짧게 끝내고 바로 처음으로 돌아가게
            sec = max(len(p) / 2 / RATE + 0.1, vcfg.get("ending_min", 2.0))
        cnt = math.ceil(sec * fps)
        counts.append(cnt)
        size = round(cnt / fps * RATE) * 2
        pcm += p[:size] + b"\x00" * max(0, size - len(p))
    total = sum(counts) / fps

    audio = base / "narration.wav"
    with wave.open(str(audio), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)

    out = base / "video.mp4"
    cmd = [ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-i", str(audio)]
    bgm = vcfg.get("bgm")
    if bgm and (ROOT / bgm).exists():
        cmd += ["-stream_loop", "-1", "-i", str(ROOT / bgm), "-filter_complex",
                f"[2:a]volume={vcfg.get('bgm_volume', 0.08)}[b];[1:a][b]amix=inputs=2:duration=first[a]",
                "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a"]
    cmd += ["-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", "-shortest", str(out)]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    before = None                    # 앞 장면의 마지막 화면 (전환용)
    for i, s in enumerate(scenes):
        still, anim, end = build_scene(c, s, scenes[i - 1] if i else None)
        done = None                  # 움직임이 끝난 뒤의 화면 (다시 그리지 않고 재사용)
        for k in range(counts[i]):
            t = k / fps
            if done is None:
                im = still.copy()
                if anim:
                    anim(im, t)
                if t >= end:
                    done = im.copy()
            else:
                im = done.copy()
            if before is not None and t < FADE:
                im = Image.blend(before, im, (k + 1) / (FADE * fps + 1))
            draw_progress(ImageDraw.Draw(im), c, i, n, (k + 1) / counts[i])
            ff.stdin.write(im.tobytes())
            if i == 0 and k == 0:
                im.save(base / "cover.png")
        im.save(frames / f"scene-{i + 1:02d}.png")
        before = im
    ff.stdin.close()
    if ff.wait() != 0:
        raise SystemExit("ffmpeg 인코딩 실패")
    print(f"영상 → {out}  ({total:.1f}초, 장면 {n}개)", file=sys.stderr)
    (base / "render.json").write_text(json.dumps({"seconds": round(total, 2), "scenes": n}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
