#!/usr/bin/env python3
"""이미 발행한 글 목록(data/published_<플랫폼>.json)에서 관련 글을 골라 준다 → render_kit.py 가 본문 중간·끝에 링크로 넣음.

목록 채우기
  python scripts/related.py --update-tistory     # 티스토리 RSS (회차마다 자동)
  python scripts/related.py --backfill-tistory   # 사이트맵으로 예전 글까지 한 번에 (처음 한 번)
  네이버는 verify_publish.py (블로그 주인이 실행) 가 확인하면서 같이 저장한다.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gates  # noqa: E402
from common import ROOT, load_yaml, settings  # noqa: E402

BRIEF = "오늘의 브리핑"  # 며칠만 지나도 낡는 글이라 링크하지 않음


# 같은 묶음의 말이 양쪽에 있으면 관련 글로 본다
TOPICS = {
    "대출·금리": "대출 주담대 마이너스통장 카드론 코픽스 DSR 금리 이자 중도상환 신용점수 빚",
    "집": "청약 월세 전세 전월세 아파트 주담대 임대 토허제 집값 분양 입주 주거 주택",
    "세금": "연말정산 세액공제 양도세 증여 홈택스 종부세 자동차세 절세 세금 체납 종합과세 소득공제",
    "투자": "ETF 배당 해외주식 미국주식 증시 코스피 코스닥 나스닥 ISA 연금계좌 연금저축 IRP 환율 엔화 비트코인",
    "저축": "예금 적금 파킹통장 CMA 청년미래적금 ISA 저축 청약통장",
    "보험·의료": "보험 실손 간병비 건보 의료 요양 질환 병원",
    "일·급여": "월급 임금 퇴직금 수당 연차 휴일 육아휴직 일자리 실업 명세서",
    "가족·상속": "상속 신탁 증여 사망보험금 부모님 연명의료 장애인",
    "소비·물가": "물가 기름값 장바구니 온누리상품권 가격 할인 항공권 배달",
    "지원·환급": "지원금 바우처 환급 K패스 상품권 근로장려금 지원",
    "사기·피해": "사기 사칭 유출 불법사금융 개인정보",
}
MIN_SCORE = 1.5  # 이보다 낮으면 억지로 채우지 않는다


def topics_of(text: str) -> set:
    t = gates._norm(text)
    return {k for k, ws in TOPICS.items() if any(gates._norm(w) in t for w in ws.split())}


def index_path(platform: str) -> Path:
    return ROOT / "data" / f"published_{platform}.json"


def load_index(platform: str) -> list[dict]:
    p = index_path(platform)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def save_posts(platform: str, posts: list[dict]) -> int:
    """주소 기준으로 합친다"""
    have = {p["url"]: p for p in load_index(platform)}
    for p in posts:
        if p.get("url") and p.get("title"):
            old = have.get(p["url"], {})
            have[p["url"]] = {"title": p["title"], "url": p["url"], "category": p.get("category") or old.get("category", ""),
                              "date": (p.get("published") or old.get("date", ""))[:10]}
    rows = sorted(have.values(), key=lambda x: (x["date"], x["url"]), reverse=True)
    index_path(platform).write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return len(rows)


def _sim(a: str, b: str) -> float:
    A, B = gates._bigrams(a), gates._bigrams(b)
    return len(A & B) / len(A | B) if A and B else 0.0


def _pillar(platform: str, words: str, posts: list) -> dict | None:
    for p in load_yaml(ROOT / "config" / "pillars.yaml")["pillars"]:
        if not any(gates._norm(k) in words for k in p["keywords"]):
            continue
        url = (p.get("urls") or {}).get(platform)
        hit = next((x for x in posts if all(gates._norm(w) in gates._norm(x["title"]) for w in p["title_words"])), None)
        if url or hit:
            return {"title": p["name"], "url": url} if url else hit
    return None


def pick(title: str, tags: str, category: str, platform: str, n: int = 3) -> list[dict]:
    posts = [p for p in load_index(platform) if p["category"] != BRIEF and _sim(p["title"], title) < 0.6
             and not re.search(r"증시.{0,12}마감|마감.{0,12}증시", p["title"])]
    keys = [k for k in (gates._norm(t) for t in tags.replace("#", " ").split()) if k and k not in gates.GENERIC_TAGS and not re.match(r"20\d\d|달라지는", k)]
    words = gates._norm(title) + " " + " ".join(keys)
    drafts = [gates.draft_meta(p) for p in (ROOT / "drafts").glob(f"*-{platform}.txt")]
    by_title = {gates._norm(d["title"]): d["tags"] for d in drafts}

    mine = topics_of(title)

    def score(p):
        t = gates._norm(p["title"])
        ptags = by_title.get(t, [])
        s = sum(2 for k in keys if k in t) + sum(2 for k in ptags if k in keys or (len(k) >= 3 and k in words))
        s += 1.5 * len(mine & topics_of(p["title"]))
        return s + 4 * _sim(p["title"], title) + (0.5 if p["category"] == category else 0)

    out = []
    pillar = _pillar(platform, words, posts)
    if pillar:
        out.append(pillar)
    # 점수가 같으면 최신 글 먼저 (목록이 최신순이고 정렬이 안정적이라 그대로 유지됨)
    for p in sorted(posts, key=score, reverse=True):
        if len(out) >= n or score(p) - (0.5 if p["category"] == category else 0) < MIN_SCORE:
            break
        if p["url"] not in [x["url"] for x in out]:
            out.append(p)
    return out


def update_tistory() -> int:
    import requests
    from verify_publish import parse_rss
    base = settings()["brand"]["tistory"].rstrip("/")
    r = requests.get(base + "/rss", timeout=20)
    r.raise_for_status()
    r.encoding = "utf-8"
    return save_posts("tistory", parse_rss(r.text))


def backfill_tistory() -> int:
    import requests
    base = settings()["brand"]["tistory"].rstrip("/")
    urls = sorted(set(re.findall(rf"<loc>({re.escape(base)}/(?:\d+|entry/[^<]+))</loc>", requests.get(base + "/sitemap.xml", timeout=20).text)))

    def one(u):
        r = requests.get(u, timeout=20)
        r.encoding = "utf-8"
        g = lambda p: html.unescape((re.search(p, r.text) or ["", ""])[1]).strip()  # noqa: E731
        cat = g(r'"categoryName"\s*:\s*"([^"]*)"')
        return {"url": u, "title": g(r'property="og:title" content="([^"]*)"'), "category": cat,
                "published": g(r'property="article:published_time" content="([^"]*)"')}
    with ThreadPoolExecutor(6) as ex:
        return save_posts("tistory", list(ex.map(one, urls)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--update-tistory", action="store_true")
    ap.add_argument("--backfill-tistory", action="store_true")
    a = ap.parse_args()
    try:
        if a.backfill_tistory:
            print("티스토리 글 목록:", backfill_tistory())
        if a.update_tistory:
            print("티스토리 글 목록:", update_tistory())
    except Exception as ex:  # 목록 갱신이 실패해도 글 발행은 계속
        print(f"[WARN] 발행 글 목록 갱신 실패: {ex}")
