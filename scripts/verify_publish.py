#!/usr/bin/env python3
"""발행 후 검증: 네이버 블로그 RSS 를 읽어 최근 초안이 제대로 올라갔는지 확인하고 리포트를 남긴다.

확인 항목: 발행 여부·URL / 카테고리 / 목록 썸네일(대표 이미지) / 태그 깨짐 / 미완성 문구
  python scripts/verify_publish.py --days 3                 # 블로그 RSS 를 직접 읽음 (블로그 주인이 실행)
  python scripts/verify_publish.py --rss-file saved.xml     # 저장해 둔 RSS 로 확인
결과: data/publish_report.json (이력 누적), 화면 요약. --notify 를 주면 문제가 있을 때 텔레그램으로도 보낸다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gates  # noqa: E402
import related  # noqa: E402
from common import KST, ROOT, settings  # noqa: E402

REPORT = ROOT / "data" / "publish_report.json"


def parse_rss(xml: str) -> list[dict]:
    posts = []
    for it in ET.fromstring(xml.strip()).iter("item"):
        g = lambda k: (it.findtext(k) or "").strip()  # noqa: E731
        desc = html.unescape(g("description"))
        try:
            when = parsedate_to_datetime(g("pubDate")).astimezone(KST).isoformat()
        except (TypeError, ValueError):
            when = ""
        posts.append({"title": html.unescape(g("title")), "url": re.sub(r"\?.*$", "", g("link") or g("guid")),
                      "category": html.unescape(g("category")), "published": when, "tag_raw": html.unescape(g("tag")),
                      "images": re.findall(r"<img[^>]+src=[\"']([^\"']+)", desc),
                      "text": re.sub(r"<[^>]+>", " ", desc)})
    return posts


def find_post(draft: dict, posts: list) -> dict | None:
    """제목이 같거나(기호 무시) 아주 비슷한 글. 사람이 붙여넣으며 제목을 살짝 고쳤을 수 있다."""
    A = gates._bigrams(draft["title"])
    best, score = None, 0.0
    for p in posts:
        B = gates._bigrams(p["title"])
        s = len(A & B) / len(A | B) if A and B else 0
        if s > score:
            best, score = p, s
    return best if score >= 0.7 else None


def check(path: Path, posts: list) -> dict:
    meta = gates.draft_meta(path)
    row = {"draft": path.stem, "title": meta["title"], "category": meta["category"], "url": "", "problems": []}
    p = find_post(meta, posts)
    if not p:
        row["problems"].append("발행된 글을 찾지 못함 (아직 안 올렸거나 제목이 다름)")
        return row
    row.update(url=p["url"], published=p["published"], thumbnail=(p["images"] or [""])[0])
    ok = [meta["category"], *settings().get("moved_categories", {}).get(meta["category"], [])]
    if p["category"] and p["category"] not in ok:
        row["problems"].append(f"카테고리가 다름: 지정 '{meta['category']}' / 실제 '{p['category']}'")
    if not p["images"]:
        row["problems"].append("목록 썸네일 없음 → 글 수정에서 맨 위 그림을 [대표]로 지정")
    elif "pstatic.net" not in p["images"][0]:
        row["problems"].append("그림이 네이버에 올라가지 않고 바깥 주소로만 걸려 있음 → 그림을 저장해 직접 첨부")
    if p["tag_raw"]:
        raw = path.read_text(encoding="utf-8")
        want = {t.lower() for t in gates.normalize_tags((re.search(r"\[태그\]\s*\n(.+)", raw) or ["", ""])[1]).replace("#", "").split()}
        got = {t.strip().lower() for t in re.split(r"[,#]", p["tag_raw"]) if t.strip()}
        broken = sorted(t for t in got if len(t) == 1 or re.search(r"[^0-9a-z가-힣_]", t))
        if broken:
            row["problems"].append(f"깨진 태그: {', '.join(broken)}")
        if want - got:
            row["problems"].append(f"빠진 태그: {', '.join(sorted(want - got))}")
    else:
        row["problems"].append("태그가 하나도 없음")
    if gates.unfinished_phrases(p["text"]):
        row["problems"].append("미완성 문구가 글 앞부분에 있음")
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=2)
    ap.add_argument("--rss-file")
    ap.add_argument("--today", help="기준 날짜 (시험용)")
    ap.add_argument("--notify", action="store_true")
    ap.add_argument("--out", default=str(REPORT))
    args = ap.parse_args()
    if args.rss_file:
        xml = Path(args.rss_file).read_text(encoding="utf-8")
    else:
        import requests
        url = settings().get("brand", {}).get("naver_rss", "")
        r = requests.get(url, timeout=20)
        r.raise_for_status()
        r.encoding = "utf-8"
        xml = r.text
    posts = parse_rss(xml)
    if not args.rss_file:
        print(f"관련 글 링크용 네이버 글 목록: {related.save_posts('naver', posts)}편")
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(KST).date()
    since = (today - dt.timedelta(days=args.days - 1)).isoformat()
    rows = [check(p, posts) for p in sorted((ROOT / "drafts").glob("*-naver.txt")) if since <= p.stem[:10] <= today.isoformat()]

    out = Path(args.out)
    hist = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    hist.update({r["draft"]: r for r in rows})
    out.write_text(json.dumps(hist, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    bad = [r for r in rows if r["problems"]]
    lines = [f"발행 확인 ({since} ~ {today}): {len(rows)}편 중 {len(rows) - len(bad)}편 정상"]
    for r in rows:
        lines.append(f"{'✗' if r['problems'] else '✓'} {r['title']}" + (f"\n   {r['url']}" if r["url"] else ""))
        lines += [f"   - {x}" for x in r["problems"]]
    print("\n".join(lines))
    if args.notify and bad:
        subprocess.run([sys.executable, "scripts/notify.py", "--notice", "\n".join(lines)[:3500]], cwd=ROOT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
