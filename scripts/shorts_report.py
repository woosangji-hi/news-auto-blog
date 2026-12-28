#!/usr/bin/env python3
"""쇼츠 주간 리포트: Analytics 지표 + 실험 판정 → 텔레그램. (.github/workflows/shorts-report.yml, 월요일)

  python scripts/shorts_report.py --log-dir log              # 리포트를 화면에 출력
  python scripts/shorts_report.py --log-dir log --send       # 텔레그램으로 전송
  python scripts/shorts_report.py --judge data/shorts/studio.csv               # 실험 판정: Studio 에서 내려받은 표 (내 PC에서)
  python scripts/shorts_report.py --proxy-check data/shorts/studio_check.csv   # 참고값이 Studio 와 얼마나 다른지 대조

API 에는 Studio 의 '계속 시청함'이 없다. 리포트의 값은 engagedViews ÷ views 로 구한 참고값이고, 판정은 Studio 표로만 한다.
구간: d1·d3·d7 = 올린 날부터 1·3·7일 뒤 날짜까지(미국 태평양 날짜 기준) → 24시간·72시간·7일을 꽉 채운 값.
"""
from __future__ import annotations

import argparse
import csv
import io
import datetime as dt
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shorts_exp as ex  # noqa: E402
import shorts_yt as yt  # noqa: E402
from common import KST, ROOT, load_yaml  # noqa: E402

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

PT = ZoneInfo("America/Los_Angeles")
METRICS = "views,engagedViews,averageViewPercentage,averageViewDuration,subscribersGained"


def shape(row: dict) -> dict:
    v = row.get("views") or 0
    return {"views": v, "stayed": round(100 * row["engagedViews"] / v, 1) if v else None,
            "avg_pct": row.get("averageViewPercentage") if v else None, "subs": row.get("subscribersGained", 0)}


def video_window(access: str, vid: str, start: dt.date, end: dt.date) -> dict:
    rows = yt.report(access, start.isoformat(), end.isoformat(), METRICS, filters=f"video=={vid}")
    return shape(rows[0]) if rows else shape({"views": 0})


def data_through(access: str, today: dt.date) -> dt.date | None:
    """Analytics 에 값이 들어온 마지막 날 (보통 2~3일 늦음)."""
    rows = yt.report(access, (today - dt.timedelta(days=14)).isoformat(), today.isoformat(), "views", dimensions="day", sort="day")
    return max((dt.date.fromisoformat(r["day"]) for r in rows if r["views"]), default=None)


def proxy_check(access: str, path: Path, tol: float = 2.0) -> bool:
    """Studio 값과 비교. 상위·중위·하위를 섞어 5편 이상이 모두 ±2%p 안이어야 통과."""
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    ok = 0
    print("영상          Studio   API     차이")
    for r in rows:
        m = video_window(access, r["video_id"], dt.date(2026, 11, 30), dt.date.fromisoformat(r["read_on"]))
        if m["stayed"] is None:
            print(f"{r['video_id']}  값 없음")
            continue
        d = m["stayed"] - float(r["stayed_pct"])
        ok += abs(d) <= tol
        print(f"{r['video_id']}  {float(r['stayed_pct']):5.1f}%  {m['stayed']:5.1f}%  {d:+5.1f}%p {'' if abs(d) <= tol else '← 벗어남'}")
    passed = len(rows) >= 5 and ok == len(rows)
    print(f"→ {'기준 안' if passed else '기준을 벗어남: 참고값으로만 사용'} ({ok}/{len(rows)})")
    return passed


def find_col(cols: list[str], *names: str) -> str:
    hit = [c for c in cols if any(n in c.replace(" ", "").lower() for n in names)]
    if len(hit) != 1:
        raise SystemExit(f"Studio 표에서 '{names[0]}' 열을 {'찾지 못했어요' if not hit else '하나로 정하지 못했어요'}. 표의 열: {', '.join(cols)}")
    return hit[0]


def read_studio(path: Path) -> dict[str, dict]:
    """Studio 고급 모드에서 내려받은 표 → {영상 ID: 계속 시청함, 평균 조회율}. '합계' 줄과 빈 값은 뺀다."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit("Studio 표가 비어 있어요.")
    cols = list(rows[0])
    stay, avg = find_col(cols, "계속시청", "stayedtowatch"), find_col(cols, "평균조회율", "averagepercentageviewed")
    val = lambda s: float(s.replace("%", "").replace(",", ""))  # noqa: E731
    return {r[cols[0]].strip(): {"stayed": val(r[stay]), "avg_pct": val(r[avg])}
            for r in rows if (r[stay] or "").strip() and (r[avg] or "").strip()}


def fetch_log(dest: Path) -> None:
    """shorts-log 브랜치의 기록을 dest 에 푼다."""
    subprocess.run(["git", "fetch", "-q", "origin", "shorts-log"], cwd=ROOT, check=True)
    tar = subprocess.run(["git", "archive", "FETCH_HEAD", "log"], cwd=ROOT, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(dest, filter="data")


def ripe(r: dict, window: str, today: dt.date) -> bool:
    return dt.datetime.fromisoformat(r["target"]).date() + dt.timedelta(days=int(window[1:])) < today


def judge(recs: list[dict], studio: dict, exc: dict, today: dt.date) -> str:
    out, win = [], exc["rules"]["window"]
    for e in exc["experiments"]:
        mine = [r for r in recs if r.get("experiment") == e["id"]]
        if not mine:
            continue
        old = [r for r in mine if ripe(r, win, today)]
        rows = [{**r, **studio[r["video_id"]]} for r in old if r["video_id"] in studio]
        c = ex.compare(rows, e["arms"], exc["rules"])
        out.append(f"[{e['title']}] 기록 {len(mine)}편, {win[1:]}일 지난 편 {len(old)}편, Studio 표에 있는 편 {len(rows)}편")
        if c["d_stayed"] is not None:
            out.append(f"  계속 시청함 {c['d_stayed']:+.1f}%p, 평균 조회율 {c['d_avg_pct']:+.1f}%p ({e['arms'][1]} − {e['arms'][0]})")
        out.append(f"  판정: {c['verdict']}")
    return "\n".join(out) or "판정할 실험 기록이 아직 없어요."


def num(v, unit: str = "", digits: int = 0) -> str:
    return "–" if v is None else f"{v:,.{digits}f}{unit}"


def build(recs: list[dict], month_views: int, cfg: dict, exc: dict, today: dt.date) -> str:
    """recs: 기록 + d3·d7 (아직 안 찬 구간은 None)."""
    g = exc["goals"]
    since = today - dt.timedelta(days=7)
    week = [r for r in recs if since <= dt.datetime.fromisoformat(r["target"]).date() < today]
    late = [r for r in week if (dt.datetime.fromisoformat(r["uploaded_at"]) - dt.datetime.fromisoformat(r["target"])).total_seconds() > 300]
    out = [f"📊 오늘의 시황 주간 리포트 {since:%m/%d}~{today - dt.timedelta(days=1):%m/%d}",
           f"발행 {len(week)}편, 5분 넘게 늦은 편 {len(late)}편", ""]
    full = [r for r in recs if r.get("d7") and dt.datetime.fromisoformat(r["target"]).date() >= today - dt.timedelta(days=21)]
    if full:
        vs = sorted((r["d7"]["views"] for r in full), reverse=True)
        top = vs[max(0, round(len(vs) * 0.1) - 1)]
        st = [r["d7"]["stayed"] for r in full if r["d7"]["stayed"] is not None]
        out += [f"[1단계 목표] 7일이 지난 최근 {len(full)}편",
                f"· 편당 중앙값 {num(median(vs))}회 (목표 {g['median_views']:,})",
                f"· 상위 10% 영상 {num(top)}회 (목표 {g['top10_views']:,})",
                f"· 최근 28일 조회수 {num(month_views)}회 (목표 월 {g['month_views']:,})",
                f"· 계속 시청함 평균 {num(mean(st) if st else None, '%', 1)} (목표 {g['stayed_pct']}%)" + " ※ 참고값, Studio 와 몇 %p 다를 수 있음", ""]
        out.append("[회차·등락 구간별] 편수 / 조회 중앙값 / 계속 시청 / 평균 조회율 / 검색 유입 중앙값")
        groups: dict = {}
        for r in full:
            groups.setdefault((r["slot"], r["band"]), []).append(r)
        for (slot, band), rs in sorted(groups.items()):
            s = [r["d7"]["stayed"] for r in rs if r["d7"]["stayed"] is not None]
            p = [r["d7"]["avg_pct"] for r in rs if r["d7"]["avg_pct"] is not None]
            q = [r["d7"].get("search") or 0 for r in rs]
            out.append(f"· {cfg['slots'][slot].get('tag', slot)} {band}: {len(rs)} / {num(median([r['d7']['views'] for r in rs]))} / "
                       f"{num(mean(s) if s else None, '%', 1)} / {num(mean(p) if p else None, '%', 1)} / {num(median(q))}")
        rank = sorted(full, key=lambda r: -r["d7"]["views"])
        out += ["", "[많이 본 편]"] + [f"· {num(r['d7']['views'])}회 {r['title']}" for r in rank[:3]]
        if len(rank) > 6:
            out += ["[적게 본 편]"] + [f"· {num(r['d7']['views'])}회 {r['title']}" for r in rank[-3:]]
    else:
        out.append("7일이 지난 기록이 아직 없어요.")
    out.append("")
    asks = []
    win = exc["rules"]["window"]
    for e in exc["experiments"]:
        rows = [{**r, **r[win]} for r in recs if r.get("experiment") == e["id"] and r.get(win)]
        if e["status"] != "running" and not rows:
            continue
        c = ex.compare(rows, e["arms"], exc["rules"])
        out.append(f"[실험] {e['title']}: " + ", ".join(f"{a} {n}편" for a, n in c["n"].items()))
        if c["d_stayed"] is not None:
            out.append(f"· (참고) 계속 시청 {c['d_stayed']:+.1f}%p, 평균 조회율 {c['d_avg_pct']:+.1f}%p ({e['arms'][1]} − {e['arms'][0]})")
        if min(c["used"].values()) >= exc["rules"]["min_per_arm"]:
            asks.append(f"'{e['title']}' 실험이 판정할 만큼 모였어요. Studio 표를 내려받아 주세요 (docs/쇼츠-실험-판정.md).")
        else:
            out.append(f"· 짝이 맞는 편수 {min(c['used'].values())}/{exc['rules']['min_per_arm']}, 더 모으는 중")
    nxt = next((e for e in exc["experiments"] if e["status"] == "planned"), None)
    if not ex.running(exc) and nxt:
        out.append(f"[다음 실험 후보] {nxt['title']}")
    out += ["", "[직접 할 일]"] + [f"· {a}" for a in asks]
    out.append("· 이번 주 많이 본 편의 질문 댓글을 고정하고, Studio 에서 관련 동영상을 연결해 주세요.")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log-dir", default="log")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--proxy-check", default="")
    ap.add_argument("--judge", default="", help="Studio 에서 내려받은 표(csv)로 실험 판정")
    args = ap.parse_args()
    if args.judge:
        with tempfile.TemporaryDirectory() as d:
            fetch_log(Path(d))
            recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(d, "log").glob("*.json"))]
        print(judge(recs, read_studio(Path(args.judge)), ex.config(), dt.datetime.now(KST).date()))
        return 0
    access, scopes = yt.token()
    if yt.S_ANALYTICS not in scopes:
        msg = "📊 쇼츠 리포트: 지표를 읽을 권한이 아직 없어요. docs/쇼츠-권한-다시받기.md 순서대로 한 번만 다시 동의해 주세요."
        print(msg)
        if args.send:
            subprocess.run([sys.executable, str(ROOT / "scripts" / "notify.py"), "--notice", msg], check=True)
        return 0
    if args.proxy_check:
        return 0 if proxy_check(access, Path(args.proxy_check)) else 1

    today = dt.datetime.now(KST).date()
    through = data_through(access, dt.datetime.now(PT).date())
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(args.log_dir).glob("*.json"))]
    recs = [r for r in recs if dt.datetime.fromisoformat(r["target"]).date() >= today - dt.timedelta(days=90)]
    for r in recs:
        day = dt.datetime.fromisoformat(r["uploaded_at"]).astimezone(PT).date()
        for k in (1, 3, 7):
            end = day + dt.timedelta(days=k)
            r[f"d{k}"] = video_window(access, r["video_id"], day, end) if through and end <= through else None
        if r["d7"]:
            src = yt.report(access, day.isoformat(), (day + dt.timedelta(days=7)).isoformat(), "views",
                            dimensions="insightTrafficSourceType", filters=f"video=={r['video_id']}")
            r["d7"]["search"] = sum(x["views"] for x in src if x["insightTrafficSourceType"] == "YT_SEARCH")
    end = through or today
    m = yt.report(access, (end - dt.timedelta(days=27)).isoformat(), end.isoformat(), "views")
    text = build(recs, m[0]["views"] if m else 0, load_yaml(ROOT / "config" / "shorts.yaml"), ex.config(), today)
    if args.send:      # 공개 저장소의 실행 기록에 지표가 남지 않도록 화면에는 찍지 않는다
        subprocess.run([sys.executable, str(ROOT / "scripts" / "notify.py"), "--notice", text[:3900]], check=True)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
