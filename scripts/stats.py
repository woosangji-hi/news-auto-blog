#!/usr/bin/env python3
"""블로그 성과 기록·주간 리포트·500명 역산.

기록 방법: 블로그 주인이 텔레그램 봇에게 한 줄로 답장하면 다음 회차가 읽어서 저장한다.
  방문 35 전체 645 이웃 28              → 오전에 보내면 어제, 오후에 보내면 오늘 숫자
  12/28 방문 16                         → 날짜를 직접 지정
  청약통장 조회 45 공감 3 댓글 1         → 글 제목 일부 + 반응 (누적값)

저장 위치
  data/stats/daily.csv   날짜별 방문자·전체·이웃·글 수
  data/stats/posts.csv   글별 날짜·제목·카테고리·종류·주소·조회·공감·댓글
  data/stats/next_week.md  다음 주 글감에 반영할 내용 (pipeline.py 가 지시문에 넣음)

  python scripts/stats.py --text "방문 35 이웃 28"   # 직접 기록
  python scripts/stats.py --goal                      # 500명 역산
  python scripts/stats.py --weekly                    # 지난주 리포트 보기
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gates  # noqa: E402
import related  # noqa: E402
from common import KST, ROOT, settings  # noqa: E402

DIR = ROOT / "data" / "stats"
DAILY_COLS = ["date", "visitors", "total", "neighbors", "posts"]
POST_COLS = ["date", "title", "category", "type", "url", "views", "likes", "comments"]
KEYS = {"방문자": "visitors", "방문": "visitors", "전체": "total", "이웃": "neighbors", "글": "posts",
        "조회": "views", "공감": "likes", "좋아요": "likes", "댓글": "comments"}
PAIR_RE = re.compile(r"(방문자|방문|전체|이웃|글|조회|공감|좋아요|댓글)\s*수?\s*[:=]?\s*(\d[\d,]*)\s*(?:명|개|회|편)?")
TYPE_KO = {"brief": "브리핑", "evergreen": "에버그린", "info_money": "경제 정보", "info_life": "생활 정보", "news": "시사·뉴스"}
ASK = ("📊 어제 네이버 숫자를 답장해 주세요 (한 줄이면 됩니다).\n예) 방문 35 전체 645 이웃 28\n"
       "반응이 온 글이 있으면 다음 줄에: 청약통장 조회 45 공감 3 댓글 1")


def _read(name: str, cols: list) -> list[dict]:
    p = DIR / name
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig", newline="") as f:
        return [{c: r.get(c, "") for c in cols} for r in csv.DictReader(f)]


def _write(name: str, cols: list, rows: list):
    DIR.mkdir(parents=True, exist_ok=True)
    with open(DIR / name, "w", encoding="utf-8-sig", newline="") as f:  # 엑셀에서 한글이 깨지지 않게 BOM
        w = csv.DictWriter(f, cols, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def num(v) -> int | None:
    return int(v) if str(v).strip().isdigit() else None


# ── 답장 읽기 ────────────────────────────────────────────
def parse_line(line: str, sent: dt.datetime) -> dict | None:
    """한 줄 → {'kind': 'daily'|'post', 'date', 'title', 값…}. 기록이 아니면 None"""
    s = line.strip()
    pairs = {KEYS[k]: int(v.replace(",", "")) for k, v in PAIR_RE.findall(s)}
    if not pairs:
        return None
    rest = PAIR_RE.sub(" ", s)
    day = sent.date() - dt.timedelta(days=1 if sent.hour < 12 else 0)
    m = re.search(r"(?:(20\d\d)[-./])?(\d{1,2})[-./](\d{1,2})|(\d{1,2})월\s*(\d{1,2})일", rest)
    if m:
        mo, d = int(m[2] or m[4]), int(m[3] or m[5])
        try:
            day = dt.date(int(m[1]) if m[1] else sent.year, mo, d)
        except ValueError:
            return None
        if day > sent.date():  # 1월에 '12/31' 을 보내면 지난해
            day = day.replace(year=day.year - 1)
        rest = rest.replace(m[0], " ")
    elif "어제" in rest:
        day = sent.date() - dt.timedelta(days=1)
    elif "오늘" in rest:
        day = sent.date()
    title = re.sub(r"어제|오늘|네이버|[,·/:]", " ", rest).strip()
    react = {k: v for k, v in pairs.items() if k in ("views", "likes", "comments")}
    daily = {k: v for k, v in pairs.items() if k not in react}
    if react and len(gates._norm(title)) >= 2:
        return {"kind": "post", "title": title, **react}
    if daily and len(gates._norm(title)) < 2:
        return {"kind": "daily", "date": day.isoformat(), **daily}
    return None


def record(text: str, sent: dt.datetime) -> list[str]:
    """여러 줄 답장을 저장하고, 확인 문구를 돌려준다"""
    notes = []
    for line in text.splitlines():
        r = parse_line(line, sent)
        if not r:
            continue
        if r.pop("kind") == "daily":
            rows = {x["date"]: x for x in _read("daily.csv", DAILY_COLS)}
            row = rows.setdefault(r["date"], {c: "" for c in DAILY_COLS})
            row.update({k: str(v) for k, v in r.items()})
            _write("daily.csv", DAILY_COLS, [rows[k] for k in sorted(rows)])
            notes.append(f"{r['date'][5:]} " + " · ".join(f"{ko} {r[k]:,}" for ko, k in
                         (("방문", "visitors"), ("전체", "total"), ("이웃", "neighbors"), ("글", "posts")) if k in r))
        else:
            rows = _read("posts.csv", POST_COLS)
            key = gates._norm(r.pop("title"))
            hits = [x for x in rows if key in gates._norm(x["title"])]
            if not hits:
                notes.append(f"'{line.strip()[:30]}' → 맞는 글을 못 찾음 (제목에 있는 말로 다시 보내 주세요)")
                continue
            hit = max(hits, key=lambda x: x["date"])
            hit.update({k: str(v) for k, v in r.items()})
            _write("posts.csv", POST_COLS, rows)
            notes.append(f"「{hit['title'][:22]}」 " + " · ".join(
                f"{ko} {r[k]:,}" for ko, k in (("조회", "views"), ("공감", "likes"), ("댓글", "comments")) if k in r))
    return notes


NOTES = ROOT / "logs" / "stats_notes.json"  # pull 단계 → pipeline 단계로 확인 문구 전달


def take_notes() -> list[str]:
    if not NOTES.exists():
        return []
    notes = json.loads(NOTES.read_text(encoding="utf-8"))
    NOTES.unlink()
    return notes


def pull_replies() -> list[str]:
    """텔레그램 답장을 읽어 저장. 주인 대화방(TELEGRAM_CHAT_ID)의 글만 본다."""
    import requests
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return []
    st = DIR / "state.json"
    last = json.loads(st.read_text(encoding="utf-8")).get("last_update", 0) if st.exists() else 0
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                         params={"offset": last + 1, "timeout": 0}, timeout=20)
        ups = r.json().get("result", []) if r.status_code == 200 else []
        if r.status_code != 200:
            print(f"[stats] 답장 읽기 실패: HTTP {r.status_code}")
    except (requests.RequestException, ValueError) as ex:
        print(f"[stats] 답장 읽기 실패: {ex.__class__.__name__}")  # 주소에 토큰이 있으므로 내용은 찍지 않음
        return []
    notes = []
    for u in ups:
        last = max(last, u["update_id"])
        m = u.get("message") or {}
        if str(m.get("chat", {}).get("id")) == str(chat) and m.get("text"):
            notes += record(m["text"], dt.datetime.fromtimestamp(m["date"], KST))
    if ups:
        DIR.mkdir(parents=True, exist_ok=True)
        st.write_text(json.dumps({"last_update": last}) + "\n", encoding="utf-8")
    print(f"[stats] 답장 {len(ups)}건 확인, 기록 {len(notes)}건")
    return notes


# ── 글 목록 ──────────────────────────────────────────────
def guess_type(category: str) -> str:
    return {"오늘의 브리핑": "brief", "경제": "info_money", "일상": "info_life", "생활": "info_life"}.get(category, "news")


def sync_posts(new: dict | None = None):
    """네이버 초안 + 발행 확인 목록(주소)을 글별 기록에 합친다. new: {초안 이름: 종류}"""
    rows = _read("posts.csv", POST_COLS)
    have = {gates._norm(r["title"]): r for r in rows}
    for p in sorted((ROOT / "drafts").glob("*-naver.txt")):
        m = gates.draft_meta(p)
        k = gates._norm(m["title"])
        if k and k not in have:
            have[k] = {**{c: "" for c in POST_COLS}, "date": m["stamp"][:10], "title": m["title"], "category": m["category"],
                       "type": (new or {}).get(p.stem) or guess_type(m["category"])}
    for x in related.load_index("naver"):
        k = gates._norm(x["title"])
        r = have.get(k) or next((v for v in have.values() if not v["url"] and related._sim(v["title"], x["title"]) >= 0.7), None)
        if not r:
            r = have[k] = {**{c: "" for c in POST_COLS}, "title": x["title"], "type": guess_type(x["category"])}
        r.update(url=x["url"], date=x["date"] or r["date"], category=x["category"] or r["category"])
    _write("posts.csv", POST_COLS, sorted(have.values(), key=lambda r: (r["date"], r["title"])))


# ── 500명 역산 ───────────────────────────────────────────
def goal(today: dt.date) -> dict:
    """쌓인 검색 글 1편이 하루 몇 명을 데려와야 하는지 거꾸로 계산한다."""
    g = settings()["goal"]
    daily = [r for r in _read("daily.csv", DAILY_COLS) if num(r["visitors"]) is not None]
    recent = [r for r in daily if r["date"] >= (today - dt.timedelta(days=7)).isoformat()][-7:] or daily[-1:]
    visitors = sum(num(r["visitors"]) for r in recent) / len(recent) if recent else 0
    stock, life, per_week = g["search_posts_now"], g["timely_life_weeks"], g["search_posts_per_week"]
    search_target = g["visitors_per_day"] * (1 - g["non_search_share"])
    table = {}
    for ever in g["evergreen_options"]:
        table[ever] = {}
        for weeks in g["horizons_weeks"]:
            alive = ever * weeks + (per_week - ever) * min(weeks, life)
            table[ever][weeks] = {"alive": alive, "need": search_target / alive}
    return {"visitors": visitors, "days": len(recent), "per_post": visitors * (1 - g["non_search_share"]) / stock,
            "search_target": search_target, "table": table, "cfg": g}


def goal_text(today: dt.date, short: bool = False) -> str:
    r, g = goal(today), settings()["goal"]
    now = f"지금: 하루 {r['visitors']:.0f}명 (기록 {r['days']}일 평균) → 검색 글 1편당 하루 약 {r['per_post']:.2f}명"
    cur = g["evergreen_per_week"]
    if short:
        w = g["horizons_weeks"][1]
        c = r["table"][cur][w]
        return (f"🎯 {now}\n{w}주 뒤 500명이 되려면 1편당 {c['need']:.1f}명 "
                f"(지금의 {c['need'] / r['per_post']:.0f}배)" if r["per_post"] else f"🎯 {now}")
    lines = [f"🎯 하루 {g['visitors_per_day']}명 역산", now, "",
             f"필요한 '검색 글 1편당 하루 방문' (주 {g['search_posts_per_week']}편을 모두 올릴 때)"]
    for ever, row in r["table"].items():
        mark = " ← 지금" if ever == cur else ""
        lines.append(f"- 에버그린 주 {ever}편({ever / g['search_posts_per_week']:.0%}){mark}: " + " / ".join(
            f"{w}주 뒤 {c['need']:.1f}명(살아 있는 글 {c['alive']}편)" for w, c in row.items()))
    lines += ["", f"가정: 방문의 {g['non_search_share']:.0%}는 이웃·재방문, 기한형 글은 {g['timely_life_weeks']}주 뒤 검색이 끊김, "
                  "에버그린은 계속 남음. 새로 쓰는 글만 계산. 기록이 쌓이면 가정을 실제 값으로 바꿔야 합니다."]
    return "\n".join(lines)


# ── 주간 리포트 ──────────────────────────────────────────
def _score(r: dict) -> int:
    """조회 1 + 공감 3 + 댓글 5 (반응은 조회보다 드물어서 더 크게 봄)"""
    return (num(r["views"]) or 0) + 3 * (num(r["likes"]) or 0) + 5 * (num(r["comments"]) or 0)


def weekly(today: dt.date) -> tuple[str, str]:
    """지난 월~일 리포트와 다음 주 지시문"""
    mon = today - dt.timedelta(days=today.weekday() + 7)
    span = lambda a, n: {(a + dt.timedelta(days=i)).isoformat() for i in range(n)}  # noqa: E731
    this, prev = span(mon, 7), span(mon - dt.timedelta(days=7), 7)
    daily = _read("daily.csv", DAILY_COLS)
    avg = lambda days: (lambda v: (sum(v) / len(v), len(v)) if v else (None, 0))(  # noqa: E731
        [num(r["visitors"]) for r in daily if r["date"] in days and num(r["visitors"]) is not None])
    (a, n), (b, bn) = avg(this), avg(prev)
    out = [f"📈 지난주 리포트 ({mon:%m/%d}~{mon + dt.timedelta(days=6):%m/%d})"]
    if a is None:
        out.append("방문자: 기록 없음 (텔레그램에 '방문 35 이웃 28' 처럼 답장하면 채워집니다)")
    else:
        diff = f", 그 전주보다 {a - b:+.0f}명" if b is not None else ""
        out.append(f"방문자: 하루 평균 {a:.0f}명 (기록 {n}일{diff})")
    nb = [(r["date"], num(r["neighbors"])) for r in daily if num(r["neighbors"]) is not None and r["date"] <= max(this)]
    if nb:
        start = [v for d, v in nb if d < min(this)]
        out.append(f"이웃: {nb[-1][1]}명" + (f" ({nb[-1][1] - start[-1]:+d})" if start else ""))
    posts = _read("posts.csv", POST_COLS)
    wk = [r for r in posts if r["date"] in this]
    by = {}
    for r in wk:
        by[r["type"]] = by.get(r["type"], 0) + 1
    out.append(f"만든 글: {len(wk)}편 (" + ", ".join(f"{TYPE_KO.get(k, k)} {v}" for k, v in sorted(by.items())) + ")" if wk else "만든 글: 없음")
    if related.load_index("naver"):
        missing = [r["title"] for r in wk if not r["url"]]
        if missing:
            out.append(f"발행이 확인 안 된 글 {len(missing)}편: " + ", ".join(f"「{t[:18]}」" for t in missing[:3]))

    # 최근 4주 글의 반응으로 다음 주 방향을 정한다
    since = (today - dt.timedelta(days=28)).isoformat()
    seen = [r for r in posts if r["date"] >= since and any(r[c] for c in ("views", "likes", "comments"))]
    guide = []
    if seen:
        top = sorted(seen, key=_score, reverse=True)[:3]
        out.append("반응 좋은 글: " + " / ".join(f"「{r['title'][:22]}」 조회 {r['views'] or 0}·공감 {r['likes'] or 0}·댓글 {r['comments'] or 0}" for r in top))
    if len(seen) >= 6:
        groups = {}
        for r in seen:
            for t in related.topics_of(r["title"]):
                groups.setdefault(t, []).append(_score(r))
        ranked = sorted(((sum(v) / len(v), k) for k, v in groups.items() if len(v) >= 2), reverse=True)
        base = sum(map(_score, seen)) / len(seen)
        good, weak = [k for s, k in ranked if s > base * 1.2][:2], [k for s, k in ranked if s < base * 0.6][-2:]
        if good:
            guide.append(f"반응이 좋았던 주제 묶음을 우선한다: {', '.join(good)} (같은 소재 반복은 금지, 새 각도로)")
        if weak:
            guide.append(f"반응이 약했던 묶음은 줄인다: {', '.join(weak)}")
        guide.append("제목 짜임은 이 글들을 참고한다: " + " / ".join(r["title"] for r in top))
    else:
        out.append(f"글별 반응 기록 {len(seen)}편 (6편부터 다음 주 주제에 반영)")
    out.append("다음 주: " + (guide[0] if guide else "기존 계획대로 (화·목·토 에버그린, 저녁은 기한이 있는 글)"))
    out.append(goal_text(today, short=True))
    return "\n".join(out), "\n".join(f"- {x}" for x in guide)


def save_weekly(today: dt.date) -> str:
    text, guide = weekly(today)
    DIR.mkdir(parents=True, exist_ok=True)
    y, w, _ = (today - dt.timedelta(days=7)).isocalendar()
    (DIR / f"report-{y}-W{w:02d}.md").write_text(text + "\n", encoding="utf-8")
    (DIR / "next_week.md").write_text(guide + ("\n" if guide else ""), encoding="utf-8")
    return text


def guidance() -> str:
    p = DIR / "next_week.md"
    t = p.read_text(encoding="utf-8").strip() if p.exists() else ""
    return "\n- **지난주 성과 반영** (사실·중복 규칙이 먼저):\n" + "\n".join("  " + x for x in t.splitlines()) if t else ""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--text")
    ap.add_argument("--pull", action="store_true", help="텔레그램 답장을 읽어 저장")
    ap.add_argument("--sync", action="store_true")
    ap.add_argument("--goal", action="store_true")
    ap.add_argument("--weekly", action="store_true")
    a = ap.parse_args()
    now = dt.datetime.now(KST)
    if a.sync or a.pull:
        sync_posts()
    if a.pull:
        got = pull_replies()
        NOTES.parent.mkdir(exist_ok=True)
        NOTES.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
    if a.text:
        print("\n".join(record(a.text, now)) or "기록할 숫자를 찾지 못함")
    if a.goal:
        print(goal_text(now.date()))
    if a.weekly:
        print(weekly(now.date())[0])
