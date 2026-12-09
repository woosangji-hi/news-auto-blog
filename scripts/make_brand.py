#!/usr/bin/env python3
"""블로그 꾸미기 이미지 (네이버·티스토리 타이틀/커버/프로필/파비콘/위젯) 를 한 번에 만든다.

  python scripts/make_brand.py --out ../블로그꾸미기
블로그 이름·소개 문구는 config/settings.yaml 의 brand 에서 읽는다.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, load_yaml  # noqa: E402
from render_kit import (BR_INK, BR_SUB, TOPICS, ImageFont, brand_canvas, draw_icon,  # noqa: E402
                        font_path, topic_row)


def F(kind: str, size: int):
    return ImageFont.truetype(font_path(kind), size)


def center(d, W, y, text, font, fill):
    d.text((W / 2, y), text, font=font, fill=fill, anchor="mm")


def icons_center(d, W, y, s, gap):
    x = (W - (3 * s + 2 * gap)) / 2
    for i, (kind, color, _, _) in enumerate(TOPICS):
        draw_icon(d, kind, int(x + i * (s + gap)), y, s, color)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    b = load_yaml(ROOT / "config" / "settings.yaml").get("brand", {})
    name, sub = b.get("name", "블로그"), "매일 아침 경제 브리핑부터 생활 돈 정보까지"

    # 네이버 PC 타이틀 966x300
    img, d = brand_canvas(966, 300)
    d.text((50, 40), name, font=F("bold", 64), fill=BR_INK)
    d.text((54, 122), sub, font=F("regular", 24), fill=BR_SUB)
    topic_row(d, 50, 176, 84, 30, 24)
    img.save(out / "네이버_타이틀_966x300.png")

    # 네이버 앱 커버 1080x1080 (가운데 정렬, 위·아래 여백 넉넉히 — 앱이 가장자리를 가림)
    img, d = brand_canvas(1080, 1080)
    icons_center(d, 1080, 330, 150, 50)
    center(d, 1080, 600, name, F("bold", 100), BR_INK)
    center(d, 1080, 690, sub, F("regular", 36), BR_SUB)
    center(d, 1080, 760, "08:10 브리핑 · 12:10 경제 · 18:10 생활", F("bold", 36), BR_INK)
    img.save(out / "네이버_모바일커버_1080x1080.png")

    # 프로필 800x800 (네이버·티스토리 공통, 동그랗게 잘려도 보이게 가운데에)
    img, d = brand_canvas(800, 800)
    icons_center(d, 800, 220, 130, 30)
    center(d, 800, 470, name[:len(name) // 2 + 1] if len(name) > 5 else name, F("bold", 104), BR_INK)
    if len(name) > 5:
        center(d, 800, 590, name[len(name) // 2 + 1:], F("bold", 104), TOPICS[2][1])
    img.save(out / "프로필_공통_800x800.png")

    # 티스토리 헤더 1920x480
    img, d = brand_canvas(1920, 480)
    d.text((120, 70), name, font=F("bold", 120), fill=BR_INK)
    d.text((126, 222), sub, font=F("regular", 40), fill=BR_SUB)
    topic_row(d, 120, 300, 120, 70, 38)
    img.save(out / "티스토리_헤더_1920x480.png")

    # 파비콘: 아이콘 3개를 겹친 작은 그림
    img, d = brand_canvas(512, 512)
    draw_icon(d, "brief", 40, 40, 250, TOPICS[0][1])
    draw_icon(d, "money", 222, 130, 250, TOPICS[1][1])
    draw_icon(d, "life", 120, 222, 250, TOPICS[2][1])
    img.save(out / "티스토리_파비콘_512x512.png")
    img.resize((48, 48)).save(out / "티스토리_파비콘.ico", sizes=[(16, 16), (32, 32), (48, 48)])

    # 사이드바 위젯 600x300
    for plat, cta in [("네이버", "이웃추가하고 매일 받아보기"), ("티스토리", "구독하고 매일 받아보기")]:
        img, d = brand_canvas(600, 300)
        center(d, 600, 50, name, F("bold", 44), BR_INK)
        icons_center(d, 600, 90, 70, 26)
        center(d, 600, 188, "08:10 · 12:10 · 18:10", F("regular", 22), BR_SUB)
        f = F("bold", 26)
        tw = d.textlength(cta, font=f)
        d.rounded_rectangle((300 - tw / 2 - 26, 216, 300 + tw / 2 + 26, 270), radius=27, fill=BR_INK)
        center(d, 600, 243, cta, f, "#FFFFFF")
        img.save(out / f"{plat}_위젯배너_600x300.png")
    print("[brand] 생성:", ", ".join(sorted(p.name for p in out.iterdir())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
