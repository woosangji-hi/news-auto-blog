#!/usr/bin/env python3
"""대본 + 음성 + 시세 → 세로 쇼츠 영상(1080x1920 MP4).

  python scripts/shorts_render.py --dir data/shorts/<stamp>

입력 (같은 폴더): data.json, script.json, audio/scene-XX.wav
출력: video.mp4, frames/ (장면·자막 단위 PNG), cover.png

화면 구성 — 위: 회차 제목·날짜 / 가운데: 지수표·막대그래프·핵심 문구 / 아래: 자막
쇼츠 화면 아래쪽과 오른쪽은 앱 버튼이 덮으므로 자막은 y 1,650 위, x 60~930 안쪽에 둔다.
색: 한국식 (상승 빨강, 하락 파랑). ffmpeg 은 imageio-ffmpeg 패키지에 들어 있는 것을 쓴다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, load_yaml  # noqa: E402

W, H = 1080, 1920
BG_TOP, BG_BOT = (10, 16, 32), (20, 30, 54)
WHITE, GREY, DIM = (245, 247, 250), (160, 170, 190), (90, 100, 125)
UP, DOWN, FLAT = (255, 82, 82), (70, 140, 255), (200, 200, 200)
ACCENT = (255, 196, 61)
PANEL = (28, 40, 68)
WEEKDAY = "월화수목금토일"
FONTS = {
    "regular": [ROOT / "fonts" / "NanumGothic-Regular.ttf", Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
                Path("C:/Windows/Fonts/malgun.ttf")],
    "bold": [ROOT / "fonts" / "NanumGothic-Bold.ttf", Path("/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"),
             Path("C:/Windows/Fonts/malgunbd.ttf")],
}
_font_cache: dict = {}


def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    k = (size, bold)
    if k not in _font_cache:
        path = next((p for p in FONTS["bold" if bold else "regular"] if p.exists()), None)
        if not path:
            raise SystemExit("한글 글꼴을 찾지 못했습니다 (fonts/NanumGothic-*.ttf)")
        _font_cache[k] = ImageFont.truetype(str(path), size)
    return _font_cache[k]


def ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


# ── 그리기 도우미 ───────────────────────────────────────
def background() -> Image.Image:
    img = Image.new("RGB", (W, H), BG_TOP)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(BG_TOP[i] + (BG_BOT[i] - BG_TOP[i]) * t) for i in range(3)))
    return img


def text_w(d: ImageDraw.ImageDraw, s: str, f) -> int:
    return int(d.textlength(s, font=f))


def wrap(d, text: str, f, max_w: int) -> list[str]:
    """한국어는 어절 단위로, 너무 긴 어절은 글자 단위로 줄바꿈."""
    lines, cur = [], ""
    for word in text.split():
        cand = (cur + " " + word).strip()
        if text_w(d, cand, f) <= max_w:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        cur = word
        while text_w(d, cur, f) > max_w:
            i = len(cur)
            while i > 1 and text_w(d, cur[:i], f) > max_w:
                i -= 1
            lines.append(cur[:i])
            cur = cur[i:]
    if cur:
        lines.append(cur)
    return lines


def center_text(d, y: int, s: str, f, fill) -> None:
    d.text(((W - text_w(d, s, f)) // 2, y), s, font=f, fill=fill)


def color_of(pct: float):
    return UP if pct > 0.005 else DOWN if pct < -0.005 else FLAT


def arrow(pct: float) -> str:
    return "▲" if pct > 0.005 else "▼" if pct < -0.005 else "−"


# ── 화면 영역 ──────────────────────────────────────────
def draw_header(d, data: dict, cfg: dict, progress: float) -> None:
    d.rectangle([0, 0, W, 12], fill=(40, 52, 80))
    d.rectangle([0, 0, int(W * progress), 12], fill=ACCENT)
    now = dt.datetime.fromisoformat(data["fetched_at"])
    center_text(d, 110, cfg["video"].get("brand", ""), font(34, False), GREY)
    center_text(d, 165, data["title"], font(72), WHITE)
    center_text(d, 262, f"{now.month}월 {now.day}일 ({WEEKDAY[now.weekday()]}) {now:%H:%M} 기준", font(38, False), GREY)


def draw_board(d, quotes: list[dict], title: str) -> None:
    center_text(d, 400, title, font(56), ACCENT)
    n = len(quotes)
    row_h = min(170, 760 // max(n, 1))
    y0 = 520 + (760 - row_h * n) // 2
    for i, q in enumerate(quotes):
        y = y0 + i * row_h
        d.rounded_rectangle([60, y + 8, W - 60, y + row_h - 8], radius=28, fill=PANEL)
        mid = y + row_h // 2
        fn = font(52)
        vw = text_w(d, q["last_text"], font(48, False))
        while fn.size > 36 and 100 + text_w(d, q["name"], fn) + 30 > 640 - vw:
            fn = font(fn.size - 2)  # 긴 이름이 가격과 겹치지 않게 글자를 줄임
        d.text((100, mid), q["name"], font=fn, fill=WHITE, anchor="lm")
        val = q["last_text"] + ("" if q["unit"] in ("", "%") else "")
        d.text((640, mid), val, font=font(48, False), fill=GREY, anchor="rm")
        chg = f"{arrow(q['change_pct'])} {q['change_text'].lstrip('+-')}"
        d.text((W - 100, mid), chg, font=font(54), fill=color_of(q["change_pct"]), anchor="rm")


def draw_bars(d, quotes: list[dict], title: str) -> None:
    """이름 칸 오른쪽에서만 막대를 그린다 — 긴 이름(마이크로소프트 등)을 막대가 덮지 않도록 이름 폭을 재서 배치."""
    center_text(d, 400, title, font(56), ACCENT)
    n = len(quotes)
    row_h = min(180, 760 // max(n, 1))
    y0 = 520 + (760 - row_h * n) // 2
    fn, fl = font(46), font(42)
    while fn.size > 34 and max(text_w(d, q["name"], fn) for q in quotes) > 360:
        fn = font(fn.size - 2)
    left = 70 + max(text_w(d, q["name"], fn) for q in quotes) + 36
    right = W - 60 - max(text_w(d, q["change_text"], fl) for q in quotes) - 20
    neg = max([-q["change_pct"] for q in quotes if q["change_pct"] < 0] or [0])
    pos = max([q["change_pct"] for q in quotes if q["change_pct"] >= 0] or [0])
    scale = (right - left) / ((neg + pos) or 1)
    cx = int(left + neg * scale)
    d.line([(cx, y0 - 10), (cx, y0 + row_h * n + 10)], fill=DIM, width=3)
    for i, q in enumerate(quotes):
        y = y0 + i * row_h
        mid = y + row_h // 2
        bw = max(int(abs(q["change_pct"]) * scale), 6)
        c = color_of(q["change_pct"])
        d.text((70, mid), q["name"], font=fn, fill=WHITE, anchor="lm")
        if q["change_pct"] >= 0:
            d.rounded_rectangle([cx, mid - 34, cx + bw, mid + 34], radius=12, fill=c)
            d.text((cx + bw + 16, mid), q["change_text"], font=fl, fill=c, anchor="lm")
        else:
            d.rounded_rectangle([cx - bw, mid - 34, cx, mid + 34], radius=12, fill=c)
            d.text((cx + 16, mid), q["change_text"], font=fl, fill=c, anchor="lm")


def draw_schedule(d, events: list[dict], labels: dict, title: str) -> None:
    """이번 주 일정 목록: 왼쪽 날짜(요일)·시각, 오른쪽 일정 이름. 시각은 한국 시간."""
    center_text(d, 400, title, font(56), ACCENT)
    n = len(events)
    row_h = min(170, 760 // max(n, 1))
    y0 = 520 + (760 - row_h * n) // 2
    for i, e in enumerate(events):
        y = y0 + i * row_h
        d.rounded_rectangle([60, y + 8, W - 60, y + row_h - 8], radius=28, fill=PANEL)
        mid = y + row_h // 2
        m = re.match(r"(\d+/\d+)\((.)\)\s*(.*)", e["kst_text"])
        day, wd, when = (m.group(1), m.group(2), m.group(3)) if m else (e["kst_text"], "", "")
        d.rounded_rectangle([90, mid - 52, 290, mid + 52], radius=20, fill=(44, 60, 98))
        d.text((190, mid - 18), f"{wd}요일" if wd else day, font=font(40), fill=ACCENT, anchor="mm")
        d.text((190, mid + 26), day, font=font(30, False), fill=GREY, anchor="mm")
        label = labels.get(e["key"], e["name"])
        fl = font(52)
        while fl.size > 36 and text_w(d, label, fl) > W - 60 - 330 - 30:
            fl = font(fl.size - 2)
        d.text((330, mid - (20 if when else 0)), label, font=fl, fill=WHITE, anchor="lm")
        if when:
            d.text((330, mid + 32), when, font=font(34, False), fill=GREY, anchor="lm")


def draw_headline(d, text: str, big: bool = True) -> None:
    f = font(104 if big else 88)
    lines = wrap(d, text, f, W - 160)[:3]
    lh = f.size + 30
    y = 520 + (700 - lh * len(lines)) // 2
    for ln in lines:
        center_text(d, y, ln, f, WHITE)
        y += lh
    d.rounded_rectangle([W // 2 - 90, y + 30, W // 2 + 90, y + 42], radius=6, fill=ACCENT)


def draw_hero(d, q: dict, tagline: str) -> None:
    """첫 화면: 주인공 이름 + 아주 큰 등락률(색·화살표) + 이유 한 줄. 첫 1초에 숫자가 눈에 들어오게."""
    c = color_of(q["change_pct"])
    fn = font(92)
    while fn.size > 60 and text_w(d, q["name"], fn) > W - 160:
        fn = font(fn.size - 4)
    center_text(d, 470, q["name"], fn, WHITE)
    txt = q["change_text"].lstrip("+-")
    if txt.endswith("%"):  # 말하는 숫자와 같게 소수 첫째 자리로 (1.06% → 1.1%)
        from decimal import ROUND_HALF_UP, Decimal
        txt = f"{Decimal(f'{abs(q['change_pct']):.2f}').quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"
    big = f"{arrow(q['change_pct'])}{txt}"
    fb = font(250)
    while fb.size > 140 and text_w(d, big, fb) > W - 100:
        fb = font(fb.size - 10)
    center_text(d, 600, big, fb, c)
    y = 600 + fb.size + 70
    d.rounded_rectangle([W // 2 - 90, y, W // 2 + 90, y + 12], radius=6, fill=ACCENT)
    ft = font(80)
    for i, ln in enumerate(wrap(d, tagline, ft, W - 160)[:2]):
        center_text(d, y + 60 + i * (ft.size + 24), ln, ft, ACCENT)


def draw_outro(d, text: str, disclaimer: str) -> None:
    draw_headline(d, text, big=False)
    bx, by = W // 2, 1060
    d.rounded_rectangle([bx - 230, by, bx + 230, by + 110], radius=55, fill=(230, 33, 23))
    center_text(d, by + 28, "구독 · 알림", font(52), WHITE)
    for i, ln in enumerate(wrap(d, disclaimer, font(30, False), W - 200)):
        center_text(d, 1200 + i * 42, ln, font(30, False), DIM)


def draw_subtitle(d, text: str) -> None:
    f = font(62)
    lines = wrap(d, text, f, 860)[:3]
    lh = f.size + 22
    y = 1600 - lh * len(lines)
    pad = 26
    box_w = max(text_w(d, ln, f) for ln in lines) + pad * 2
    d.rounded_rectangle([(W - box_w) // 2, y - pad, (W + box_w) // 2, y + lh * len(lines) + pad - 18],
                        radius=24, fill=(0, 0, 0))
    for ln in lines:
        center_text(d, y, ln, f, WHITE)
        y += lh


def split_subtitles(narration: str) -> list[str]:
    """문장 → 화면 자막 덩어리(최대 ~26자)."""
    sents = [s.strip() for s in re.split(r"(?<=[.?!])\s+", narration) if s.strip()]
    chunks = []
    for s in sents:
        words, cur = s.split(), ""
        for w in words:
            if len((cur + " " + w).strip()) > 26 and cur:
                chunks.append(cur)
                cur = w
            else:
                cur = (cur + " " + w).strip()
        if cur:
            chunks.append(cur)
    return chunks or [narration]


# ── 음성 ───────────────────────────────────────────────
def load_pcm(path: Path) -> bytes:
    """어떤 WAV 든 24kHz 모노 16bit PCM 으로 맞춘다."""
    r = subprocess.run([ffmpeg(), "-v", "error", "-i", str(path), "-ar", "24000", "-ac", "1", "-f", "s16le", "-"],
                       capture_output=True, check=True)
    return r.stdout


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    args = ap.parse_args()
    base = Path(args.dir)
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    data = json.loads((base / "data.json").read_text(encoding="utf-8"))
    script = json.loads((base / "script.json").read_text(encoding="utf-8"))
    qmap = {q["key"]: q for q in data["quotes"]}
    emap = {e["key"]: e for e in data.get("events", [])}
    labels = {x["key"]: x["label"] for x in script.get("event_labels", [])}
    frames = base / "frames"
    frames.mkdir(exist_ok=True)
    for old in frames.glob("*.png"):
        old.unlink()

    gap = 0.25  # 장면 사이 숨 고르기
    pcm, timeline = b"", []  # timeline: (png, seconds)
    scenes = script["scenes"]
    durs = []
    for i in range(len(scenes)):
        p = load_pcm(base / "audio" / f"scene-{i + 1:02d}.wav") + b"\x00\x00" * int(24000 * gap)
        pcm += p
        durs.append(len(p) / 2 / 24000)
    total = sum(durs)

    elapsed = 0.0
    for i, (s, dur) in enumerate(zip(scenes, durs), 1):
        subs = split_subtitles(s["narration"])
        weights = [max(len(c), 4) for c in subs]
        for j, (sub, wgt) in enumerate(zip(subs, weights), 1):
            sec = dur * wgt / sum(weights)
            img = background()
            d = ImageDraw.Draw(img)
            draw_header(d, data, cfg, (elapsed + sec) / total)
            qs = [qmap[k] for k in s["keys"] if k in qmap]
            if s["visual"] == "board" and qs:
                draw_board(d, qs, s["headline"])
            elif s["visual"] == "schedule" and any(k in emap for k in s["keys"]):
                draw_schedule(d, [emap[k] for k in s["keys"] if k in emap], labels, s["headline"])
            elif s["visual"] == "bars" and qs:
                draw_bars(d, qs, s["headline"])
            elif s["visual"] == "outro":
                draw_outro(d, s["headline"], cfg.get("disclaimer", ""))
            elif i == 1 and script.get("hook_key") in qmap:
                draw_hero(d, qmap[script["hook_key"]], script.get("cover_text") or s["headline"])
            else:
                draw_headline(d, script["cover_text"] if i == 1 else s["headline"])
            draw_subtitle(d, sub)
            d.text((W - 60, 1880), f"시세: {data.get('quote_source', '')}", font=font(26, False), fill=DIM, anchor="rd")
            png = frames / f"s{i:02d}-{j:02d}.png"
            img.save(png)
            if i == 1 and j == 1:
                img.save(base / "cover.png")
            timeline.append((png, sec))
            elapsed += sec

    audio = base / "narration.wav"
    import wave

    with wave.open(str(audio), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm)

    concat = base / "frames.txt"
    lines = []
    for png, sec in timeline:
        lines += [f"file '{png.resolve().as_posix()}'", f"duration {sec:.3f}"]
    lines.append(f"file '{timeline[-1][0].resolve().as_posix()}'")  # concat 입력은 마지막 파일을 한 번 더 적어야 길이가 맞음
    concat.write_text("\n".join(lines) + "\n", encoding="utf-8")

    fps = cfg["video"].get("fps", 30)
    out = base / "video.mp4"
    cmd = [ffmpeg(), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-i", str(audio)]
    bgm = cfg["video"].get("bgm")
    if bgm and (ROOT / bgm).exists():
        cmd += ["-stream_loop", "-1", "-i", str(ROOT / bgm), "-filter_complex",
                f"[2:a]volume={cfg['video'].get('bgm_volume', 0.08)}[b];[1:a][b]amix=inputs=2:duration=first[a]",
                "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a"]
    cmd += ["-vf", f"fps={fps},format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", "-shortest", str(out)]
    subprocess.run(cmd, check=True)
    print(f"영상 → {out}  ({total:.1f}초, 화면 {len(timeline)}장)", file=sys.stderr)
    (base / "render.json").write_text(json.dumps({"seconds": round(total, 2), "frames": len(timeline)}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
