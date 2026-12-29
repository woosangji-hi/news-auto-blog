#!/usr/bin/env python3
"""블로그용 그래프·표 그림. 휴대폰(폭 약 360)에서 읽히도록 1080 폭에 글자를 크게 그린다.

색은 역할로만 쓴다: 파랑 = 값, 빨강·파랑 화살표 = 오름·내림(국내 증시 관례), 회색 = 보조 글자.
"""
from __future__ import annotations

import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, PAD, SS = 1080, 56, 2  # SS: 크게 그린 뒤 줄여서 곡선을 매끈하게
INK, SUB, HAIR, PAPER, NAVY = "#1F2937", "#5B6472", "#E3E7ED", "#FFFFFF", "#13294B"
SERIES = ["#257DE0", "#F47230", "#00B894"]  # 색각 이상 검증을 마친 순서
UP, DOWN = "#D32F2F", "#1565C0"
CHANGE_RE = re.compile(r"등락|변동|증감|전일|대비|수익률|변화")


@lru_cache(None)
def _cmap(path: str) -> frozenset:
    from fontTools.ttLib import TTFont
    return frozenset(TTFont(path, fontNumber=0).getBestCmap())


def clean(text, font_file: str) -> str:
    """글꼴에 없는 기호를 같은 뜻의 글자로 (∼→~, ㎞→km). 그래도 없으면 뺀다 — 네모로 깨지지 않게."""
    have, out = _cmap(font_file), []
    swap = {"∼": "~", "〜": "~", "～": "~", "−": "-", "–": "-", "—": "-", "→": "→", "⇒": "→", "․": "·", "‧": "·", "•": "·"}
    for ch in str(text):
        ch = swap.get(ch, ch)
        if ord(ch) in have or ch == "\n":
            out.append(ch)
        else:
            alt = unicodedata.normalize("NFKC", ch)
            out.append("".join(c for c in alt if ord(c) in have) or (">" if ch == "→" else ""))
    return "".join(out)


def comma(cell: str, header: str = "") -> str:
    """'7418.97' → '7,418.97' (연도와 이미 쉼표가 있는 값은 그대로)"""
    s = str(cell).strip()
    m = re.fullmatch(r"([+-]?)(\d{4,})(\.\d+)?(\D{0,4})", s)
    if not m or re.search(r"연도|년도", header) or (len(m[2]) == 4 and m[4].startswith("년")) or \
            (len(m[2]) == 4 and not m[3] and not m[4] and 1900 <= int(m[2]) <= 2100) or m[2].startswith("0"):
        return s
    return f"{m[1]}{int(m[2]):,}{m[3] or ''}{m[4]}"


def change(cell: str, header: str) -> tuple[str, int]:
    """등락 칸 → (화살표 붙인 글자, 방향 1/-1/0)"""
    s = str(cell).strip()
    if not CHANGE_RE.search(header):
        return s, 0
    two = re.fullmatch(r"([+\-−▲▼])\s*([\d,.]+\D{0,3}?)\s*\(\s*([+\-−▲▼])?\s*([\d.]+%)\s*\)", s)
    if two and (two[3] is None or (two[1] in "+▲") == (two[3] in "+▲")):  # '-11.96 (-0.16%)'
        d = 1 if two[1] in "+▲" else -1
        return f"{'▲' if d > 0 else '▼'} {comma(two[2])} ({two[4]})", d
    m = re.fullmatch(r"([+\-−▲▼])\s*([\d,.]+)\s*(%p?|포인트|원|달러)?", s)
    if not m:
        return s, 0
    if float(m[2].replace(",", "") or 0) == 0:
        return s.lstrip("+-−▲▼"), 0
    d = 1 if m[1] in "+▲" else -1
    unit = m[3] or ("%" if "%" in header else "")
    return f"{'▲' if d > 0 else '▼'} {comma(m[2])}{unit}", d


def table_view(spec: dict) -> tuple[list, list, list]:
    """화면에 보일 (머리글, 칸, 방향). 그림과 HTML 표가 같은 값을 쓴다."""
    raw = [str(h) for h in spec["headers"]]
    rows, dirs = [], []
    for r in spec["rows"]:
        cells, ds = [], []
        for c, h in zip(r, raw):
            t, d = change(c, h)
            cells.append(t if d else comma(t, h))
            ds.append(d)
        rows.append(cells)
        dirs.append(ds)
    for j, h in enumerate(raw):  # 한 칸이라도 ▼·▲ 면 부호 없는 양수에도 ▲ 를 붙여 통일
        if CHANGE_RE.search(h) and any(d[j] for d in dirs):
            for r, d in zip(rows, dirs):
                if not d[j] and re.fullmatch(r"[\d,.]+\s*%?p?", r[j]) and float(re.sub(r"[^\d.]", "", r[j]) or 0) > 0:
                    r[j], d[j] = change("+" + r[j], h)
    heads = []
    for j, h in enumerate(raw):  # 칸마다 %가 붙었으면 머리글의 (%)는 뺀다
        heads.append(re.sub(r"\s*\(%\)", "", h) if any(d[j] for d in dirs) and all("%" in r[j] or r[j] in ("0", "0.00") for r in rows) else h)
    return heads, rows, dirs


NUMERIC_RE = re.compile(r"[▲▼+\-]?\s*[\d,.]+\s*(\([\d.]+%\)|%p?|원|달러|포인트|만\s?원|억\s?원|조\s?원|명|건|배|분|회)?")


def numeric_cols(rows: list) -> list[bool]:
    return [j > 0 and all(NUMERIC_RE.fullmatch(r[j].strip()) for r in rows) for j in range(len(rows[0]))]


class Canvas:
    def __init__(self, h: int, reg: str, bold: str):
        self.reg, self.bold = reg, bold
        self.im = Image.new("RGB", (W * SS, int(h) * SS), PAPER)
        self.d = ImageDraw.Draw(self.im)

    def font(self, size, bold=False):
        return ImageFont.truetype(self.bold if bold else self.reg, int(size * SS))

    def width(self, s, size, bold=False):
        return self.d.textlength(clean(s, self.bold if bold else self.reg), font=self.font(size, bold)) / SS

    def text(self, x, y, s, size, color=INK, bold=False, anchor="lm"):
        self.d.text((x * SS, y * SS), clean(s, self.bold if bold else self.reg), font=self.font(size, bold), fill=color, anchor=anchor)

    def box(self, a, b, c, e, color, r=0, corners=None):
        self.d.rounded_rectangle((a * SS, b * SS, c * SS, e * SS), radius=r * SS, fill=color, corners=corners)

    def line(self, pts, color, w):
        self.d.line([(x * SS, y * SS) for x, y in pts], fill=color, width=int(w * SS), joint="curve")

    def dot(self, x, y, r, color, ring=4):
        for rr, c in ((r + ring, PAPER), (r, color)):
            self.d.ellipse(((x - rr) * SS, (y - rr) * SS, (x + rr) * SS, (y + rr) * SS), fill=c)

    def wrap(self, s, size, max_w, bold=False) -> list[str]:
        """띄어쓰기에서 줄바꿈, 한 낱말이 너무 길면 글자에서 자름"""
        out, cur = [], ""
        for word in clean(s, self.bold if bold else self.reg).split():
            if self.width((cur + " " + word).strip(), size, bold) <= max_w:
                cur = (cur + " " + word).strip()
                continue
            if cur:
                out.append(cur)
            cur = ""
            for ch in word:
                if self.width(cur + ch, size, bold) > max_w and cur:
                    out.append(cur)
                    cur = ""
                cur += ch
        return out + [cur] if cur or not out else out

    def save(self, out: Path):
        self.im.resize((W, self.im.height // SS), Image.LANCZOS).save(out, optimize=True)


def fmt(v, unit="") -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".") + unit if v % 1 else f"{v:,.0f}{unit}"


def ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    """1·2·5 단위의 깔끔한 눈금"""
    if hi == lo:  # 값이 모두 같으면 위아래로 여유를 준다
        pad = abs(hi) * 0.02 or 1
        lo, hi = lo - pad, hi + pad
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    a = math.floor(lo / step) * step
    out = [a]
    while out[-1] < hi - step * 1e-9:
        out.append(round(out[-1] + step, 10))
    return out


def _head(c: Canvas, title: str, sub: str, legend: list) -> float:
    """제목(왼쪽 강조 막대) + 단위 + 범례. 다음에 그릴 y 를 돌려준다"""
    lines = c.wrap(title, 42, W - PAD * 2 - 26, True)
    y = 44
    c.box(PAD, y + 4, PAD + 8, y + 54 * len(lines) - 4, SERIES[0], 4)
    for ln in lines:
        c.text(PAD + 26, y + 27, ln, 42, INK, True)
        y += 54
    if sub:
        c.text(PAD + 26, y + 24, sub, 28, SUB)
        y += 44
    if legend:
        x, y = PAD + 26, y + 34
        for i, name in enumerate(legend):
            c.box(x, y - 11, x + 22, y + 11, SERIES[i % 3], 5)
            c.text(x + 34, y, name, 30)
            x += 34 + c.width(name, 30) + 40
        y += 18
    return y + 26


def _measure_head(c, title, sub, legend):
    return 44 + 54 * len(c.wrap(title, 42, W - PAD * 2 - 26, True)) + (44 if sub else 0) + (52 if legend else 0) + 26


def chart(out: Path, spec: dict, reg: str, bold: str):
    labels, series = [str(x) for x in spec["labels"]], spec["series"]
    unit, kind = spec.get("unit", ""), spec.get("type", "bar")
    short = unit if len(unit) <= 3 else ""  # '포인트' 처럼 긴 단위는 제목 아래에 한 번만
    if unit == "포인트" or len(series) > 1 and len(unit) > 1:
        short = ""
    sub = f"단위: {unit}" if unit and not short else ""
    legend = [s.get("name", "") for s in series] if len(series) > 1 else []
    m = Canvas(10, reg, bold)
    top = _measure_head(m, spec["title"], sub, legend)
    note = spec.get("note", "")
    foot = 70 if note else 36
    allv = [v for s in series for v in s["values"]]

    if kind == "line":
        h = top + 470 + 70 + foot
        c = Canvas(h, reg, bold)
        y0 = _head(c, spec["title"], sub, legend) + 30
        tk = ticks(min(allv), max(allv))
        if (min(allv) - tk[0]) < (tk[-1] - tk[0]) * 0.16:  # 최저값 숫자가 날짜와 겹치지 않게 한 칸 내린다
            tk.insert(0, round(tk[0] - (tk[1] - tk[0]), 10))
        lo, hi, y1 = tk[0], tk[-1], y0 + 420
        left = PAD + max(c.width(fmt(t), 26) for t in tk) + 22
        right = W - PAD - 50
        X = lambda i: left + 40 + (right - left - 40) * i / max(1, len(labels) - 1)  # noqa: E731
        Y = lambda v: y1 - (y1 - y0) * (v - lo) / (hi - lo)  # noqa: E731
        for t in tk:
            c.line([(left, Y(t)), (W - PAD, Y(t))], HAIR, 1.5)
            c.text(left - 16, Y(t), fmt(t), 26, SUB, anchor="rm")
        step = max(1, math.ceil(len(labels) / 7))
        for i, lb in enumerate(labels):
            if i % step == 0 or i == len(labels) - 1:
                c.text(X(i), y1 + 38, lb, 28, INK if i == len(labels) - 1 else SUB, i == len(labels) - 1, "mm")
        for k, s in enumerate(series):
            v, col = s["values"], SERIES[k % 3]
            c.line([(X(i), Y(a)) for i, a in enumerate(v)], col, 6)
            for i, a in enumerate(v):
                c.dot(X(i), Y(a), 11 if i == len(v) - 1 else 8, col)
            # 숫자는 마지막 값과 최고·최저만 (모두 붙이면 읽히지 않음)
            show = {len(v) - 1} if len(series) > 1 else {len(v) - 1, v.index(max(v)), v.index(min(v))}
            for i in show:
                near = [v[j] for j in (i - 1, i + 1) if 0 <= j < len(v)]
                above = v[i] >= sum(near) / len(near) if near else True  # 선이 지나가지 않는 쪽에 쓴다
                big = i == len(v) - 1
                t = fmt(v[i], short)
                half = c.width(t, 34 if big else 28, big) / 2
                x = min(max(X(i), left + half), W - 24 - half)
                c.text(x, Y(v[i]) + (-42 if above else 42), t, 34 if big else 28, INK if big else SUB, big, "mm")
    elif len(series) > 1 or (kind == "bar" and len(labels) >= 5 and max(map(len, labels)) <= 6 and min(allv) >= 0):
        # 세로 막대: 항목이 많은 시기별 값이나 여러 계열
        h = top + 440 + 70 + foot
        c = Canvas(h, reg, bold)
        y0 = _head(c, spec["title"], sub, legend) + 46
        lo, hi, y1 = min(0, min(allv)), max(0, max(allv)), y0 + 380
        Y = lambda v: y1 - (y1 - y0) * (v - lo) / ((hi - lo) or 1)  # noqa: E731
        band = (W - PAD * 2) / len(labels)
        bw = min(84 if len(series) == 1 else 130, band * 0.86 / len(series))
        texts = [fmt(v, short) for v in allv]
        room = band if len(series) == 1 else bw
        size = next((z for z in (32, 28, 24, 20) if max(c.width(t, z, True) for t in texts) <= room - 8), 18)
        ls = next((z for z in (28, 26, 24, 22) if all(c.width(w, z) <= band - 8 for lb in labels for w in lb.split())), 20)
        for i, lb in enumerate(labels):
            cx = PAD + band * (i + 0.5)
            for k, s in enumerate(series):
                v = s["values"][i]
                x = cx + (k - len(series) / 2) * bw + 3
                a, b = sorted((Y(0), Y(v)))
                c.box(x, a, x + bw - 6, max(b, a + 2), SERIES[k % 3], 8, (v >= 0, v >= 0, v < 0, v < 0))
                c.text(x + (bw - 6) / 2, Y(v) + (-24 if v >= 0 else 24), fmt(v, short), size, INK, True, "mm")
            for q, ln in enumerate(c.wrap(lb, ls, band - 8)[:2]):
                c.text(cx, max(y1, Y(0)) + 36 + q * 34, ln, ls, INK, anchor="mm")
        c.line([(PAD, Y(0)), (W - PAD, Y(0))], "#B8C0CC", 2)
    else:
        # 가로 막대: 이름은 막대 위, 값은 막대 끝 (휴대폰에서 이름이 잘리지 않음)
        vals = series[0]["values"]
        rowh = 124
        h = top + rowh * len(labels) + 10 + foot
        c = Canvas(h, reg, bold)
        y = _head(c, spec["title"], sub, legend) + 6
        neg = min(vals) < 0
        room = max(c.width(fmt(v, short), 40, True) for v in vals) + 24
        span = W - PAD * 2 - room * (2 if neg and max(vals) > 0 else 1)
        lo, hi = min(0, min(vals)), max(0, max(vals))
        zero = PAD + (room if neg and hi > 0 else 0) + span * (-lo) / ((hi - lo) or 1)
        flip = neg and hi <= 0  # 전부 하락이면 왼쪽에서 시작해 크기를 비교하기 쉽게
        if flip:
            zero = PAD
        for lb, v in zip(labels, vals):
            c.text(PAD, y + 24, c.wrap(lb, 32, W - PAD * 2)[0], 32, SUB)
            L = span * abs(v) / ((hi - lo) or 1)
            col = (UP if v >= 0 else DOWN) if neg else SERIES[0]
            if v >= 0 or flip:
                c.box(zero, y + 52, zero + max(L, 4), y + 100, col, 12, (False, True, True, False))
                c.text(zero + L + 18, y + 76, fmt(v, short), 40, INK, True)
            else:
                c.box(zero - max(L, 4), y + 52, zero, y + 100, col, 12, (True, False, False, True))
                c.text(zero - L - 18, y + 76, fmt(v, short), 40, INK, True, "rm")
            y += rowh
    if note:
        c.text(PAD, h - 38, note, 24, SUB)
    c.save(out)


def table(out: Path, spec: dict, reg: str, bold: str):
    heads, rows, dirs = table_view(spec)
    num = numeric_cols(rows)
    c = Canvas(10, reg, bold)
    n, inner, gap = len(heads), W - PAD * 2, 22
    # 열 너비: 가장 긴 낱말은 안 잘리게, 남는 폭은 글 길이에 비례해서
    for size in (32, 30, 28, 26, 24):  # 들어가는 가장 큰 글자
        need, want = [], []
        for j in range(n):
            cells = [heads[j]] + [r[j] for r in rows]
            words = [w for t in cells for w in ([t] if num[j] else str(t).split() or [""])]
            need.append(max(c.width(w, size, True) for w in words) + gap * 2)
            want.append(max(c.width(t, size, True) for t in cells) + gap * 2)
        if sum(want) <= inner or sum(need) <= inner * 0.8:
            break
    if sum(want) <= inner:
        cols = [w * inner / sum(want) for w in want]
    else:
        need = [w * min(1, inner / sum(need)) for w in need]
        extra = [max(0, a - b) for a, b in zip(want, need)]
        cols = [b + (inner - sum(need)) * e / (sum(extra) or 1) for b, e in zip(need, extra)]
    lh = int(size * 1.4)
    wrapped = [[c.wrap(t, size, cols[j] - gap * 2 + 2, j == 0) for j, t in enumerate(r)] for r in rows]
    hw = [c.wrap(t, size - 2, cols[j] - gap * 2 + 2, True) for j, t in enumerate(heads)]
    hh = lh * max(map(len, hw)) + 34
    rh = [lh * max(map(len, r)) + 44 for r in wrapped]
    top = _measure_head(c, spec["title"], "", [])
    note = spec.get("note", "")
    h = top + hh + sum(rh) + (74 if note else 40)
    c = Canvas(h, reg, bold)
    y = _head(c, spec["title"], "", [])
    xs = [PAD + sum(cols[:j]) for j in range(n)]

    def put(lines, j, y, hgt, size, color, b):
        for q, ln in enumerate(lines):
            yy = y + hgt / 2 + (q - (len(lines) - 1) / 2) * lh
            if num[j]:
                c.text(xs[j] + cols[j] - gap, yy, ln, size, color, b, "rm")
            else:
                c.text(xs[j] + gap, yy, ln, size, color, b)

    c.box(PAD, y, W - PAD, y + hh, NAVY, 14)
    for j in range(n):
        put(hw[j], j, y, hh, size - 2, PAPER, True)
    y += hh
    for i, r in enumerate(wrapped):
        for j in range(n):
            d = dirs[i][j]
            put(r[j], j, y, rh[i], size, UP if d > 0 else DOWN if d < 0 else INK, j == 0 or bool(d) or num[j])
        y += rh[i]
        c.line([(PAD, y), (W - PAD, y)], HAIR if i < len(rows) - 1 else "#B8C0CC", 2)
    if note:
        c.text(PAD, h - 38, note, 24, SUB)
    c.save(out)
