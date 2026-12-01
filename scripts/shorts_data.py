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
    (_, prev), (d_last, last) = days[-2], days[-1]
    return {"date": d_last, "last": last, "prev": prev, "session": "close",
            "history": [{"date": d, "close": round(c, 4)} for d, c in days[-5:]]}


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
    if last is None or not prev:
        raise ValueError("데이터 부족")
    session = "live"
    pre = (meta.get("currentTradingPeriod") or {}).get("pre") or {}
    if pre.get("start") and pre.get("end") and pre["start"] <= ts < pre["end"]:
        session = "pre"
    return {"date": dt.datetime.fromtimestamp(ts, tz).date().isoformat(),
            "time": dt.datetime.fromtimestamp(ts, KST).strftime("%H:%M"),
            "last": last, "prev": prev, "session": session, "history": []}


def wait_settled(symbols: list[str], expect_date: str, interval_sec: int = 150, max_wait_min: int = 15,
                 sleep=None) -> str:
    """종가 확정 확인: 지정 종목의 마지막 거래일이 expect_date 이고, interval_sec 간격으로 두 번 받은 값이
    같으면 '확정'으로 본다. 아직 바뀌고 있으면 max_wait_min 까지 다시 확인한다.
    반환: "settled"(확정) / "holiday"(끝까지 오늘 시세가 없음 = 휴장) / "unsettled"(값이 계속 바뀜·조회 실패)"""
    import time

    sleep = sleep or time.sleep
    deadline = dt.datetime.now(KST) + dt.timedelta(minutes=max_wait_min)

    def snap():
        out = {}
        for s in symbols:
            q = quote_daily(s)
            out[s] = (q["date"], round(q["last"], 2))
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
            if prev == cur:
                print(f"[OK] 종가 확정: {cur}", file=sys.stderr)
                return "settled"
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
    fn = quote_live if slot.get("data_mode") == "live" else quote_daily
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


def collect_headlines(sources_file: Path, window_hours: int, limit: int) -> list[dict]:
    srcs = [s for s in load_yaml(sources_file).get("sources", []) if s.get("enabled", True)]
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    slot = cfg["slots"][args.slot]
    now = dt.datetime.now(KST)
    quotes = collect_quotes(slot)
    heads = collect_headlines(ROOT / slot["sources"], slot.get("window_hours", 12), cfg["script"].get("max_headlines", 25))
    out = {"slot": args.slot, "title": slot["title"], "fetched_at": now.isoformat(),
           "ok": len([q for q in quotes if q["group"] == "index"]) >= 2,
           "quote_source": "Yahoo Finance", "quotes": quotes, "headlines": heads}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"시세 {len(quotes)}건 · 헤드라인 {len(heads)}건 → {args.out}", file=sys.stderr)
    return 0 if out["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
