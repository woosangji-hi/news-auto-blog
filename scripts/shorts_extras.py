"""모든 회차에 공통으로 붙는 것 (실험 아님): 엔딩 장면 · 설명란 첫 줄 · 태그 · 질문 댓글. 숫자는 시세 표에서만 가져온다."""
from __future__ import annotations

import datetime as dt

from shorts_calc import rounded, signed_pct
from shorts_schedule import occurrences

WD = "월화수목금토일"


def market_open(slot_name: str, day: dt.date) -> bool:
    """그날 그 회차가 실제로 나오는지 (한국·미국 휴장일이면 쉰다)."""
    import holidays

    from shorts_data import krx_closed

    if slot_name == "kr_close":
        return not krx_closed(day)
    if slot_name in ("us_close", "us_pre"):
        d = day - dt.timedelta(days=1 if slot_name == "us_close" else 0)
        return d.weekday() < 5 and d not in holidays.NYSE(years=d.year)
    return True


def next_episode(cfg: dict, slot_name: str, now: dt.datetime) -> tuple[dt.datetime, str]:
    """지금 만드는 편 다음에 올라갈 편."""
    today = [p for p, n in occurrences(cfg["slots"], now.date(), 1) if n == slot_name]
    base = max([now, *today])
    return next((p, n) for p, n in occurrences(cfg["slots"], now.date(), 10) if p > base and market_open(n, p.date()))


def ending(cfg: dict, slot_name: str, now: dt.datetime) -> dict:
    post, name = next_episode(cfg, slot_name, now)
    e, s = cfg["ending"], cfg["slots"][name]
    gap = (post.date() - now.date()).days
    day = "오늘" if gap == 0 else "내일" if gap == 1 else f"{WD[post.weekday()]}요일"
    spoken = e["spoken_time"][s["post_at"]]
    part, clock = spoken.split(" ", 1)
    say = f"{day} {spoken}" if gap else spoken
    return {"visual": "end", "narration": f"{say}, {s['next_name']}에서 이어집니다.", "keys": [],
            "headline": f"{day} {part} {int(s['post_at'][:2]) % 12 or 12}시", "sub1": s["next_name"], "sub2": e["reason"], "points": []}


def _stamp(data: dict, q: dict | None) -> str:
    now = dt.datetime.fromisoformat(data["fetched_at"])
    if data.get("data_mode") == "live" or not q or not q.get("date"):
        return f"{now.month}/{now.day}"
    return f"{int(q['date'][5:7])}/{int(q['date'][8:10])}"


def search_text(data: dict, script: dict, cfg: dict) -> tuple[str, list[str]]:
    """(설명란 첫 줄, 유튜브 태그). 주인공이 종목이면 '종목명 주가'가 반드시 들어간다."""
    slot = cfg["slots"][data["slot"]]
    name = slot["search_name"]
    if data.get("topic"):
        term = data["topic"]["term"]
        line, lead = f"{term} 뜻, 1분 증시 용어", [term, f"{term} 뜻"]
    else:
        q = next((x for x in data["quotes"] if x["key"] == (script.get("hook") or {}).get("key")), None)
        if data["slot"] == "week_ahead" or not q:
            line, lead = f"{name} {_stamp(data, None)}", []
        else:
            label = f"{q['name']} 주가" if q["group"] == "stock" else q["name"]
            move = signed_pct(q) if rounded(q) else "보합"
            line = f"{label} {move}, {name} {_stamp(data, q)}"
            lead = [q["name"], label]
    tags = lead + [name] + slot.get("hashtags", []) + cfg.get("base_hashtags", []) + script.get("hashtags", [])
    return line, list(dict.fromkeys(t.lstrip("#") for t in tags if t))[:15]


def hashtags(data: dict, script: dict, cfg: dict, limit: int = 5) -> list[str]:
    """설명란 해시태그 3~5개: 종목 → 종목주가 → 회차 → 시황 → 대본이 고른 것."""
    slot = cfg["slots"][data["slot"]]
    q = next((x for x in data["quotes"] if x["key"] == (script.get("hook") or {}).get("key")), None)
    if data.get("topic"):
        lead = [data["topic"]["term"]] + slot["hashtags"][:2]
    elif q and q["group"] == "stock":
        lead = [q["name"], f"{q['name']}주가", slot["hashtags"][0], "시황"]
    else:
        lead = ([q["name"]] if q else []) + slot["hashtags"][:2] + ["시황"]
    tags = [t.lstrip("#").replace(" ", "") for t in lead + script.get("hashtags", [])]
    return list(dict.fromkeys(t for t in tags if t))[:limit]


def comment(data: dict, script: dict, cfg: dict) -> str:
    """질문형 댓글. 매수·매도를 묻거나 권하지 않는다."""
    if data.get("topic"):
        pool, who = cfg["comments"]["explain"], data["topic"]["term"]
    else:
        q = next((x for x in data["quotes"] if x["key"] == (script.get("hook") or {}).get("key")), None)
        pool = cfg["comments"].get(data["slot"]) or cfg["comments"]["default"]
        who = q["name"] if q else "코스피"
    now = dt.datetime.fromisoformat(data["fetched_at"])
    text = pool[now.date().toordinal() % len(pool)].replace("{이름}", who)
    return text.replace("{장날}", next_krx_day(now))


def next_krx_day(now: dt.datetime) -> str:
    """다음에 열리는 한국장: '오늘'(9시 전) / '내일' / '월요일'"""
    from shorts_data import krx_closed

    d = now.date() if now.hour < 9 else now.date() + dt.timedelta(days=1)
    while krx_closed(d):
        d += dt.timedelta(days=1)
    gap = (d - now.date()).days
    return "오늘" if gap == 0 else "내일" if gap == 1 else f"{WD[d.weekday()]}요일"
