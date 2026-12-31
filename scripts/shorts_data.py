#!/usr/bin/env python3
"""쇼츠 회차별 재료 수집: 시세(Yahoo Finance 차트 데이터) + 최근 헤드라인(RSS).

  python scripts/shorts_data.py --slot us_close --out data/shorts/<stamp>/data.json

블로그 쪽 seen.json(중복 방지 기록)은 건드리지 않는다 — 같은 뉴스를 블로그와 쇼츠가 함께 써도 된다.
시세는 Claude가 아니라 이 파일이 정한 숫자만 영상·대본에 쓰인다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import KST, ROOT, load_yaml  # noqa: E402
from collect import entry_time, read_feed, title_key  # noqa: E402

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) news-auto-blog/1.0"


def _chart(sym: str, params: dict) -> dict:
    r = requests.get(URL.format(sym=requests.utils.quote(sym)), params=params, headers={"User-Agent": UA}, timeout=15)
    r.raise_for_status()
    return r.json()["chart"]["result"][0]


def quote_daily(sym: str) -> dict:
    """전일 종가 대비 (마감 브리핑용). 최근 5거래일 추이 포함."""
    res = _chart(sym, {"range": "10d", "interval": "1d"})
    tz = dt.timezone(dt.timedelta(seconds=res["meta"].get("gmtoffset", 0)))
    closes = res["indicators"]["quote"][0]["close"]
    days = [(dt.datetime.fromtimestamp(ts, tz).date().isoformat(), c)
            for ts, c in zip(res["timestamp"], closes) if c is not None]
    if len(days) < 2:
        raise ValueError("데이터 부족")
    (d_prev, prev), (d_last, last) = days[-2], days[-1]
    # Yahoo 가 전날 종가를 빠뜨리는 날이 있다(2026-12-16: 코스피 15일 값이 비어 이틀 전과 비교 → -1.57%, 실제 +0.59%).
    # 바로 앞 거래일 값이 비었거나 평일이 건너뛰어졌으면 1일 차트의 '직전 종가'로 바꾼다.
    blank = any(c is None and d_prev < dt.datetime.fromtimestamp(ts, tz).date().isoformat() < d_last
                for ts, c in zip(res["timestamp"], closes))
    a, b = dt.date.fromisoformat(d_prev), dt.date.fromisoformat(d_last)
    skipped = any((a + dt.timedelta(days=i)).weekday() < 5 for i in range(1, (b - a).days))
    if blank or skipped:
        p1 = _chart(sym, {"range": "1d", "interval": "5m"})["meta"].get("chartPreviousClose")
        if not p1:
            raise ValueError(f"{d_prev} 다음 거래일 종가가 비어 있음")
        if abs(p1 / prev - 1) > 1e-4:
            print(f"[INFO] {sym} 직전 종가 보정: {prev:.2f}({d_prev}) → {p1:.2f}", file=sys.stderr)
        prev = p1
    mt = res["meta"].get("regularMarketTime")
    return {"date": d_last, "last": last, "prev": prev, "session": "close",
            "market_time": dt.datetime.fromtimestamp(mt, tz).isoformat() if mt else "",   # 마지막 체결 시각 (거래소 현지)
            "history": [{"date": d, "close": round(c, 4)} for d, c in days[-5:]]}


def quote_weekly(sym: str) -> dict:
    """지난 한 주(5거래일) 성적: 마지막 종가 vs 5거래일 전 종가 (월요일 '이번 주 일정' 회차용)."""
    res = _chart(sym, {"range": "1mo", "interval": "1d"})
    tz = dt.timezone(dt.timedelta(seconds=res["meta"].get("gmtoffset", 0)))
    closes = res["indicators"]["quote"][0]["close"]
    days = [(dt.datetime.fromtimestamp(ts, tz).date().isoformat(), c)
            for ts, c in zip(res["timestamp"], closes) if c is not None]
    if len(days) < 6:
        raise ValueError("데이터 부족")
    return {"date": days[-1][0], "last": days[-1][1], "prev": days[-6][1], "session": "week",
            "history": [{"date": d, "close": round(c, 4)} for d, c in days[-6:]]}


def quote_live(sym: str) -> dict:
    """지금 시세(프리마켓·선물 포함) vs 전일 종가 (프리장 브리핑용)."""
    res = _chart(sym, {"range": "1d", "interval": "5m", "includePrePost": "true"})
    meta = res["meta"]
    tz = dt.timezone(dt.timedelta(seconds=meta.get("gmtoffset", 0)))
    pts = [(ts, c) for ts, c in zip(res.get("timestamp") or [], res["indicators"]["quote"][0]["close"]) if c is not None]
    if pts:
        ts, last = pts[-1]
    else:
        ts, last = meta.get("regularMarketTime"), meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    # 오늘 정규장이 아직 안 열린 프리마켓이면 Yahoo의 chartPreviousClose는 '그 전날' 종가(예: 월요일 아침에
    # 목요일 종가)를 준다. 이때 직전 정규장 종가는 regularMarketPrice 이므로 그것을 기준으로 삼는다.
    rmt, rmp = meta.get("regularMarketTime"), meta.get("regularMarketPrice")
    if ts and rmt and rmp and dt.datetime.fromtimestamp(rmt, tz).date() < dt.datetime.fromtimestamp(ts, tz).date():
        prev = rmp
    if last is None or not prev:
        raise ValueError("데이터 부족")
    session = "live"
    pre = (meta.get("currentTradingPeriod") or {}).get("pre") or {}
    if pre.get("start") and pre.get("end") and pre["start"] <= ts < pre["end"]:
        session = "pre"
    return {"date": dt.datetime.fromtimestamp(ts, tz).date().isoformat(),
            "time": dt.datetime.fromtimestamp(ts, KST).strftime("%H:%M"),
            "last": last, "prev": prev, "session": session, "history": []}


def drop_old_index(quotes: list[dict], now: dt.datetime, max_min: int = 30) -> list[dict]:
    """선물 시세가 멈춰 있으면(2026-12-31 Yahoo 가 21:04 값에서 멈춤) '지금 시세'로 쓰지 않고 뺀다.
    종목은 빼지 않는다: 휴장 확인이 종목의 날짜를 본다."""
    out = []
    for q in quotes:
        if q["group"] == "index" and q.get("time"):
            at = dt.datetime.combine(now.date(), dt.time(*map(int, q["time"].split(":"))), KST)
            age = (now - at).total_seconds() / 60 % 1440
            if age > max_min or (now.date() - dt.date.fromisoformat(q["date"])).days > 1:
                print(f"[WARN] {q['name']} 시세가 {q['date']} {q['time']} 에 멈춰 있어 뺍니다", file=sys.stderr)
                continue
        out.append(q)
    return out


def enough(quotes: list[dict], slot: dict) -> bool:
    """지수 2개 이상. 프리장처럼 stocks_only_ok 인 회차는 지수(선물)가 없어도 종목 3개면 종목끼리 비교해 만든다."""
    n = {g: sum(q["group"] == g for q in quotes) for g in ("index", "stock")}
    return n["index"] >= 2 or bool(slot.get("stocks_only_ok")) and n["stock"] >= 3


def wait_settled(symbols: list[str], expect_date: str, interval_sec: int = 150, max_wait_min: int = 15,
                 sleep=None, close_time: str = "") -> str:
    """종가 확정 확인: 지정 종목의 마지막 거래일이 expect_date 이고, interval_sec 간격으로 두 번 받은 값이
    같으면 '확정'으로 본다. close_time("15:30")을 주면 마지막 체결 시각이 그 이후인 값만 인정한다 —
    동시호가(15:20~15:30) 동안 지수가 멈춰 있고 Yahoo 는 20분 늦게 주므로, '두 번 같음'만으로는 종가 전 값을
    확정으로 착각한다(2026-12-17 코스피 +2.19% 로 올림, 실제 +2.26%). 아직 바뀌고 있으면 max_wait_min 까지 다시 확인한다.
    반환: "settled"(확정) / "holiday"(끝까지 오늘 시세가 없음 = 휴장) / "unsettled"(값이 계속 바뀜·조회 실패)"""
    import time

    sleep = sleep or time.sleep
    deadline = dt.datetime.now(KST) + dt.timedelta(minutes=max_wait_min)

    before_close: list[str] = []

    def snap():
        before_close.clear()
        out = {}
        for s in symbols:
            q = quote_daily(s)
            mt = q.get("market_time", "")
            date = q["date"]
            if close_time and date == expect_date and not (mt[:10] == expect_date and mt[11:16] >= close_time):
                before_close.append(f"{s} {mt[11:19]}")
            out[s] = (date, round(q["last"], 2))
        return out

    prev, seen_today = None, False
    while True:
        try:
            cur = snap()
        except Exception as ex:
            print(f"[WARN] 종가 확인 중 시세 실패: {ex}", file=sys.stderr)
            cur = None
        if cur and all(d == expect_date for d, _ in cur.values()):
            seen_today = True
            if before_close:
                print(f"종가 체결({close_time}) 전 시세: {before_close} → 기다림", file=sys.stderr)
                cur = None
            elif prev == cur:
                print(f"[OK] 종가 확정: {cur}", file=sys.stderr)
                return "settled"
            if cur:
                print(f"종가 확인 중 {dt.datetime.now(KST):%H:%M:%S} {cur} → {interval_sec}초 뒤 다시 확인", file=sys.stderr)
        else:
            print(f"오늘({expect_date}) 시세가 아직 없음: {cur}", file=sys.stderr)
        prev = cur
        if dt.datetime.now(KST) + dt.timedelta(seconds=interval_sec) > deadline:
            print(f"[WARN] {max_wait_min}분 안에 종가가 확정되지 않음", file=sys.stderr)
            return "unsettled" if seen_today else "holiday"
        sleep(interval_sec)


def fmt_value(v: float, unit: str) -> str:
    if unit == "%":
        return f"{v:.2f}%"
    if abs(v) >= 1000:
        return f"{v:,.0f}" if abs(v) >= 100000 else f"{v:,.2f}"
    return f"{v:,.2f}"


def collect_quotes(slot: dict) -> list[dict]:
    out = []
    fn = {"live": quote_live, "weekly": quote_weekly}.get(slot.get("data_mode"), quote_daily)
    for i, s in enumerate(slot["symbols"], 1):
        try:
            q = fn(s["sym"])
        except Exception as ex:  # 하나 실패해도 계속
            print(f"[WARN] {s['name']} 시세 실패: {ex}", file=sys.stderr)
            continue
        unit = s.get("unit", "")
        chg = q["last"] - q["prev"]
        pct = chg / q["prev"] * 100
        item = {"key": f"Q{i}", "sym": s["sym"], "name": s["name"], "group": s.get("group", "index"), "unit": unit,
                **q, "last": round(q["last"], 4), "prev": round(q["prev"], 4),
                "change": round(chg, 4), "change_pct": round(pct, 2),
                "last_text": fmt_value(q["last"], unit),
                # 금리는 %가 아니라 bp(0.01%p)로 말하는 게 자연스럽다
                "change_text": (f"{chg * 100:+.0f}bp" if unit == "%" else f"{pct:+.2f}%")}
        out.append(item)
        print(f"[OK] {s['name']} {item['last_text']} ({item['change_text']})", file=sys.stderr)
    return out


# ── 이번 주 일정 (월요일 회차) ─────────────────────────────
FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"   # Forex Factory 주간 경제일정 (무료 공개 JSON)
NASDAQ_URL = "https://api.nasdaq.com/api/calendar/earnings"          # 나스닥 실적발표 일정
WD = "월화수목금토일"


def kst_label(t: dt.datetime) -> str:
    """12/10(목) 밤 10:30 — 시청자가 듣는 한국 시간 표현."""
    part = "새벽" if t.hour < 6 else "아침" if t.hour < 12 else "오후" if t.hour < 18 else "밤"
    h12 = t.hour if t.hour <= 12 else t.hour - 12
    return f"{t.month}/{t.day}({WD[t.weekday()]}) {part} {h12}:{t.minute:02d}"


def collect_econ(cfg: dict, start: dt.datetime, end: dt.datetime) -> list[dict]:
    import time

    for wait in (60, 180, 0):   # Forex Factory 는 짧은 시간에 여러 번 받으면 429(잠시 거절) → 기다렸다 재시도
        r = requests.get(FF_URL, headers={"User-Agent": UA}, timeout=20)
        if r.status_code != 429 or not wait:
            break
        print(f"[INFO] 경제일정 429 → {wait}초 뒤 재시도", file=sys.stderr)
        time.sleep(wait)
    r.raise_for_status()
    main, other = set(cfg.get("econ_countries", ["USD"])), set(cfg.get("other_high", []))
    out = []
    for e in r.json():
        t = dt.datetime.fromisoformat(e["date"]).astimezone(KST)
        if not start <= t < end:
            continue
        keep = (e["country"] in main and e["impact"] in ("High", "Medium")) or (e["country"] in other and e["impact"] == "High")
        if not keep:
            continue
        out.append({"kind": "econ", "country": e["country"], "name": e["title"], "impact": e["impact"],
                    "kst": t.isoformat(), "kst_text": kst_label(t),
                    "forecast": e.get("forecast", ""), "previous": e.get("previous", "")})
    return out


def collect_earnings(cfg: dict, start: dt.datetime, end: dt.datetime) -> list[dict]:
    """미국 날짜 기준 실적 일정 → 한국 시간 표현. 장 시작 전 발표 = 그날 한국 밤, 장 마감 후 = 다음 날 한국 새벽."""
    min_cap, out = cfg.get("earnings_min_cap_usd", 30e9), []
    h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json"}
    monday = start.date() - dt.timedelta(days=start.weekday())
    day, last = monday, monday + dt.timedelta(days=4)   # 미국 날짜 기준 이번 주 월~금
    fails = 0
    while day <= last and fails < 2:     # 나스닥 서버가 응답이 없으면 두 번만 기다리고 실적 없이 진행
        if day.weekday() < 5:
            try:
                r = requests.get(NASDAQ_URL, params={"date": day.isoformat()}, headers=h, timeout=20)
                r.raise_for_status()
                rows = ((r.json().get("data") or {}).get("rows")) or []
            except Exception as ex:
                fails += 1
                print(f"[WARN] 실적 일정 {day} 실패: {ex}", file=sys.stderr)
                rows = []
            for row in rows:
                try:
                    cap = float(row["marketCap"].replace("$", "").replace(",", ""))
                except (ValueError, AttributeError):
                    continue
                if cap < min_cap:
                    continue
                timing = row.get("time", "")
                if timing == "time-after-hours":
                    k = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(6, 0), KST)
                    when, txt = "장 마감 후", f"{k.month}/{k.day}({WD[k.weekday()]}) 새벽"
                elif timing == "time-pre-market":
                    k = dt.datetime.combine(day, dt.time(21, 0), KST)
                    when, txt = "장 시작 전", f"{k.month}/{k.day}({WD[k.weekday()]}) 밤"
                else:
                    k = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(12, 0), KST)
                    when, txt = "시각 미정", f"{day.month}/{day.day}({WD[day.weekday()]}) 미국 날짜·시각 미정"
                out.append({"kind": "earnings", "country": "USD", "name": row["name"], "symbol": row["symbol"],
                            "market_cap_b": round(cap / 1e9), "us_date": day.isoformat(), "when": when,
                            "kst": k.isoformat(), "kst_text": txt, "eps_forecast": row.get("epsForecast", "")})
        day += dt.timedelta(days=1)
    out.sort(key=lambda x: -x["market_cap_b"])
    return out[: cfg.get("earnings_max", 10)]


def krx_closed(d: dt.date) -> bool:
    """한국 증시 휴장일: 주말·공휴일·대체공휴일·연말(12/31)."""
    import holidays

    return d.weekday() >= 5 or d in holidays.KR(years=d.year) or (d.month, d.day) == (12, 31)


def _kr_event(d: dt.date, hhmm: str | None, when: str, name: str, **kw) -> dict:
    h, m = map(int, (hhmm or "12:00").split(":"))
    t = dt.datetime.combine(d, dt.time(h, m), KST)
    return {"kind": "kr", "country": "KRW", "name": name, "kst": t.isoformat(),
            "kst_text": f"{d.month}/{d.day}({WD[d.weekday()]}) {when}", **kw}


def collect_kr(cfg: dict, start: dt.datetime, end: dt.datetime) -> list[dict]:
    """한국 일정: 금통위(설정 파일) + 자동 계산(선물·옵션 만기, 수출입동향, 휴장, 금통위 의사록) + 추가 일정."""
    import holidays

    cal = load_yaml(ROOT / cfg.get("kr_calendar", "config/kr_calendar.yaml"))
    days = [start.date() + dt.timedelta(days=i) for i in range((end.date() - start.date()).days)]
    inweek = set(days)
    out = []
    for d in days:  # 평일 휴장
        if d.weekday() < 5 and krx_closed(d):
            name = holidays.KR(years=d.year, language="ko").get(d) or "연말 휴장"
            out.append(_kr_event(d, None, "종일", f"한국 증시 휴장 ({name})", importance="High"))
    for ym in {(d.year, d.month) for d in days}:  # 선물·옵션 만기: 둘째 목요일, 휴장이면 그 전 거래일
        first = dt.date(*ym, 1)
        exp = first + dt.timedelta(days=(3 - first.weekday()) % 7 + 7)
        while krx_closed(exp):
            exp -= dt.timedelta(days=1)
        if exp in inweek:
            quarterly = ym[1] in (3, 6, 9, 12)
            out.append(_kr_event(exp, "15:20", "장 마감 무렵",
                                 "선물·옵션 동시만기일" if quarterly else "옵션 만기일",
                                 importance="High" if quarterly else "Medium"))
    for d in days:  # 수출입동향: 매월 1일 오전 9시
        if d.day == 1:
            prev = (d - dt.timedelta(days=1))
            out.append(_kr_event(d, "09:00", "오전 9:00", f"{prev.month}월 수출입동향 발표", importance="High"))
    for ds in cal.get("bok_rate_decisions") or []:
        md = dt.date.fromisoformat(str(ds))
        if md in inweek:
            out.append(_kr_event(md, "10:00", "오전", "한국은행 기준금리 결정 (금통위)", importance="High"))
        minutes = md + dt.timedelta(days=15)                 # 2주가 지난 뒤 첫 화요일
        minutes += dt.timedelta(days=(1 - minutes.weekday()) % 7)
        if minutes in inweek:
            out.append(_kr_event(minutes, "16:00", "오후 4:00",
                                 f"금통위 의사록 공개 ({md.month}/{md.day} 회의)", importance="Medium"))
    for x in cal.get("extra") or []:
        d = dt.date.fromisoformat(str(x["date"]))
        if d in inweek:
            hh = x.get("time")
            out.append(_kr_event(d, hh, (kst_label(dt.datetime.combine(d, dt.time(*map(int, hh.split(":"))), KST))
                                         .split(" ", 1)[1] if hh else "날짜만 확정"), x["name"],
                                 importance=x.get("importance", "High")))
    if not cal.get("bok_rate_decisions") or max(str(x) for x in cal["bok_rate_decisions"]) < start.date().isoformat():
        print("[WARN] kr_calendar.yaml 에 앞으로의 금통위 날짜가 없습니다 — 새해 일정을 넣어 주세요", file=sys.stderr)
    return out


def collect_events(cfg: dict, now: dt.datetime) -> list[dict]:
    start = now - dt.timedelta(hours=1)
    end = dt.datetime.combine(now.date() + dt.timedelta(days=7 - now.weekday()), dt.time(0, 0), KST)  # 다음 월요일 0시
    events = []
    for fn in (collect_econ, collect_kr, collect_earnings):
        try:
            got = fn(cfg, start, end)
            events += got
            print(f"[OK] {fn.__name__}: {len(got)}건", file=sys.stderr)
        except Exception as ex:
            print(f"[WARN] {fn.__name__} 실패: {ex}", file=sys.stderr)
    events.sort(key=lambda e: e["kst"])
    for i, e in enumerate(events, 1):
        e["key"] = f"E{i}"
    return events


def collect_headlines(sources_file, window_hours: int, limit: int) -> list[dict]:
    files = sources_file if isinstance(sources_file, list) else [sources_file]
    srcs = [s for f in files for s in load_yaml(ROOT / f).get("sources", []) if s.get("enabled", True)]
    cutoff = dt.datetime.now(KST) - dt.timedelta(hours=window_hours)
    seen, items = set(), []
    for s in srcs:
        try:
            feed = read_feed(s["url"], 15)
        except Exception as ex:
            print(f"[WARN] {s['name']} 피드 실패: {ex}", file=sys.stderr)
            continue
        for e in feed.entries[:30]:
            t = entry_time(e)
            title = (e.get("title") or "").strip()
            key = title_key(title)
            if not title or not t or t < cutoff or key in seen:
                continue
            seen.add(key)
            items.append({"title": title, "source": s["name"], "link": e.get("link", ""), "time": t.strftime("%m-%d %H:%M")})
    items.sort(key=lambda x: x["time"], reverse=True)
    return items[:limit]


def check_close_news(quotes: list[dict], heads: list[dict], name: str, today: str) -> list[str]:
    """언론의 마감 속보('코스피, 0.59% 오른 5,039.69 마감')와 우리 시세가 같은지. 다르면 무엇이 다른지 돌려준다.
    속보가 2건 이상 같은 값을 말할 때만 비교한다."""
    from collections import Counter

    q = next((x for x in quotes if x["name"] == name), None)
    if not q:
        return [f"{name} 시세 없음"]
    levels, pcts = Counter(), Counter()
    for h in heads:
        t = h["title"]
        if name not in t or "마감" not in t or "장중" in t or not h["time"].startswith(today[5:]):
            continue
        seg = re.split(r"코스닥|나스닥", t[t.index(name):])[0]
        for m in re.findall(r"(?<![\d.,])(\d,?\d{3}\.\d{2})(?!\d)", seg):
            levels[float(m.replace(",", ""))] += 1
        m = re.search(r"(\d+\.\d{2})\s*%", seg)
        up, down = re.search(r"상승|오른|오름|올라|올랐|급등|↑", seg), re.search(r"하락|내린|내림|내려|내렸|급락|↓", seg)
        if m and bool(up) != bool(down):
            pcts[float(m.group(1)) * (1 if up else -1)] += 1
    errs = []
    for seen, ours, label, tol in ((levels, q["last"], "종가", 0.02), (pcts, q["change_pct"], "등락률", 0.015)):
        if seen and (top := seen.most_common(1)[0])[1] >= 2 and abs(top[0] - ours) > tol:
            errs.append(f"{name} {label}: 우리 {ours:.2f} ≠ 마감 속보 {top[0]:.2f} ({top[1]}건)")
    return errs


def pick_topic(slot: dict, today: dt.date) -> dict:
    """설명편 주제: 시작일 이후 설명편 요일마다 다음 주제 (SHORTS_TOPIC=id 로 지정 가능)."""
    import os

    book = load_yaml(ROOT / slot["explain"])
    topics = book["topics"]
    if want := os.getenv("SHORTS_TOPIC"):
        return next(t for t in topics if t["id"] == want)
    start = dt.date.fromisoformat(str(book["start"]))
    days = set(slot.get("days", range(7)))
    n = sum(1 for i in range((today - start).days + 1) if (start + dt.timedelta(days=i)).weekday() in days)
    return topics[max(n - 1, 0) % len(topics)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    slot = cfg["slots"][args.slot]
    now = dt.datetime.now(KST)
    if slot.get("explain"):          # 설명편: 시세·뉴스 없이 주제 목록의 사실만
        topic = pick_topic(slot, now.date())
        out = {"slot": args.slot, "title": slot["title"], "fetched_at": now.isoformat(), "ok": True,
               "quote_source": "", "change_basis": "", "quotes": [], "headlines": [], "events": [], "topic": topic}
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"설명편 주제: {topic['term']} ({topic['id']}) → {args.out}", file=sys.stderr)
        return 0
    if slot.get("events") and now.weekday() >= 5:   # 주말에 시험하면 다가오는 월요일 아침 기준으로 만든다
        now = dt.datetime.combine(now.date() + dt.timedelta(days=7 - now.weekday()), dt.time(7, 35), KST)
        print(f"[INFO] 주말 실행 → {now:%m/%d} 월요일 기준으로 만듦", file=sys.stderr)
    quotes = collect_quotes(slot)
    heads = collect_headlines(slot["sources"], slot.get("window_hours", 12),
                              slot.get("max_headlines", cfg["script"].get("max_headlines", 25)))
    events = collect_events(slot["events"], now) if slot.get("events") else []
    if slot.get("data_mode") == "live":
        quotes = drop_old_index(quotes, now)
    ok = enough(quotes, slot) and (bool(events) or not slot.get("events"))
    if slot.get("verify_close") and quotes:
        today = next((q["date"] for q in quotes if q["name"] == slot["verify_close"]), "")
        if bad := check_close_news(quotes, heads, slot["verify_close"], today):
            print("[중단] 시세가 언론 마감 속보와 다름 (틀린 숫자로 올리지 않음)\n  " + "\n  ".join(bad), file=sys.stderr)
            ok = False
    out = {"slot": args.slot, "title": slot["title"], "fetched_at": now.isoformat(), "ok": ok,
           "quote_source": "Yahoo Finance" + (" · 일정: Forex Factory, Nasdaq" if events else "")
                           + (", 한국은행·한국거래소" if any(e["kind"] == "kr" for e in events) else ""),
           "change_basis": "지난주 대비(5거래일)" if slot.get("data_mode") == "weekly" else "전일 대비",
           "quotes": quotes, "headlines": heads, "events": events}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"시세 {len(quotes)}건 · 헤드라인 {len(heads)}건 · 일정 {len(events)}건 → {args.out}", file=sys.stderr)
    return 0 if out["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
