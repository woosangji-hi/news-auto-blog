#!/usr/bin/env python3
"""쇼츠 회차 사슬: 다음 회차까지 기다렸다가 shorts.yml 을 켜고, 곧바로 다음 대기를 이어서 켠다 (shorts-timer.yml 이 실행).

GitHub 예약(cron)은 6~7시간씩 늦기도 하지만 workflow_dispatch 는 몇 초 안에 시작한다. 그래서 cron 은 사슬이 끊겼을 때만 쓴다.
안전장치: ① 저장소 변수 SHORTS_STOP=1 이면 멈춤 ② 하루 실행 횟수 한도 ③ 발행이 확인되지 않은 회차는 텔레그램 알림

  python scripts/shorts_schedule.py --plan             # 앞으로 일주일 발행 계획만 보기
  python scripts/shorts_schedule.py [--after ISO시각]   # GitHub Actions 전용
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import KST, ROOT, load_yaml  # noqa: E402

MAX_WAIT = dt.timedelta(minutes=340)     # 작업 제한 355분 안에서 한 번에 기다릴 수 있는 시간


def on_day(slot: dict, day: dt.date) -> dt.datetime:
    h, m = map(int, slot["post_at"].split(":"))
    return dt.datetime.combine(day, dt.time(h, m), KST)


def occurrences(slots: dict, first: dt.date, days: int) -> list[tuple[dt.datetime, str]]:
    """first 부터 days 일 동안의 (목표 시각, 회차) 를 시간 순으로."""
    out = []
    for i in range(days):
        day = first + dt.timedelta(days=i)
        out += [(on_day(s, day), name) for name, s in slots.items() if day.weekday() in s.get("days", range(7))]
    return sorted(out)


def late_limit(slot: dict, cfg: dict) -> dt.timedelta:
    return dt.timedelta(minutes=slot.get("late_max_min", cfg["schedule"]["late_max_min"]))


def next_slot(cfg: dict, now: dt.datetime, after: dt.datetime | None = None) -> tuple[dt.datetime, str]:
    """아직 올릴 수 있는 가장 빠른 회차. after(방금 켠 회차의 목표 시각)가 있으면 그다음부터."""
    for post, name in occurrences(cfg["slots"], now.date() - dt.timedelta(days=1), 10):
        if now <= post + late_limit(cfg["slots"][name], cfg) and (after is None or post > after):
            return post, name
    raise RuntimeError("다음 회차를 찾지 못함")


def last_due(cfg: dict, now: dt.datetime) -> tuple[dt.datetime, str] | None:
    """발행이 끝났어야 하는 가장 최근 회차 (목표 시각 + check_after_min 이 지난 것)."""
    grace = dt.timedelta(minutes=cfg["schedule"]["check_after_min"])
    done = [x for x in occurrences(cfg["slots"], now.date() - dt.timedelta(days=2), 3) if x[0] + grace <= now]
    return done[-1] if done else None


def key(kind: str, post: dt.datetime, name: str) -> str:
    return f"{kind}-{post:%Y%m%d}-{name}"


# ── GitHub ───────────────────────────────────────────
def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def marker_exists(name: str) -> bool:
    n = gh("api", f"repos/{os.environ['GH_REPO']}/actions/artifacts?name={name}",
           "--jq", "[.artifacts[]|select(.expired|not)]|length")
    return int(n or 0) > 0


def recent_runs(hours: int = 24) -> int:
    rows = json.loads(gh("run", "list", "-w", "shorts-timer.yml", "-L", "100", "--json", "createdAt,conclusion"))
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    return sum(1 for r in rows if r["conclusion"] not in ("cancelled", "skipped")
               and dt.datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00")) > since)


def notify(text: str) -> None:
    print(text, flush=True)
    subprocess.run([sys.executable, str(ROOT / "scripts" / "notify.py"), "--notice", text], check=False)


def check_missing(cfg: dict, now: dt.datetime) -> None:
    """최근 회차가 올라갔거나(posted) 휴장으로 쉬었는지(skipped) 확인하고, 아니면 한 번만 알린다."""
    due = last_due(cfg, now)
    if not due:
        return
    try:
        if any(marker_exists(key(k, *due)) for k in ("posted", "skipped", "alerted")):
            return
    except Exception as ex:
        print(f"[WARN] 발행 기록 확인 실패: {ex}", flush=True)
        return
    notify(f"⚠️ 쇼츠 발행 누락: {due[0]:%m/%d %H:%M} {cfg['slots'][due[1]]['title']} 편이 올라간 기록이 없어요.")
    (ROOT / "alerted_key.txt").write_text(key("alerted", *due), encoding="utf-8")   # 워크플로가 표식으로 남김


def sleep_until(t: dt.datetime) -> None:
    s = (t - dt.datetime.now(KST)).total_seconds()
    if s > 0:
        print(f"{dt.datetime.now(KST):%m/%d %H:%M} → {t:%m/%d %H:%M} 까지 {s / 60:.0f}분 대기", flush=True)
        time.sleep(s)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--after", default="")
    args = ap.parse_args()
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    sc, now = cfg["schedule"], dt.datetime.now(KST)
    if args.plan:
        for post, name in occurrences(cfg["slots"], now.date(), 7):
            if post > now:
                print(f"{post:%m/%d}({'월화수목금토일'[post.weekday()]}) {post:%H:%M}  {cfg['slots'][name]['title']}")
        return 0

    if os.getenv("SHORTS_STOP", "").strip() in ("1", "true", "on"):
        print("중단 스위치(SHORTS_STOP)가 켜져 있어 멈춥니다.")
        return 0
    runs = recent_runs()
    if runs > sc["max_chain_runs_per_day"]:
        notify(f"⛔ 쇼츠 예약이 24시간 동안 {runs}번 실행돼 한도({sc['max_chain_runs_per_day']}번)를 넘었어요. 자동으로 멈췄어요.")
        return 1

    end = now + MAX_WAIT
    post, name = next_slot(cfg, now, dt.datetime.fromisoformat(args.after) if args.after else None)
    slot = cfg["slots"][name]
    start = post - dt.timedelta(minutes=slot.get("lead_min", 15) + sc["dispatch_early_min"])
    print(f"다음 회차: {post:%m/%d %H:%M} {slot['title']} (켜는 시각 {start:%m/%d %H:%M})", flush=True)

    # 기다리는 동안 앞 회차가 제대로 올라갔는지 한 번 확인한다
    check_missing(cfg, now)
    grace = dt.timedelta(minutes=sc["check_after_min"], seconds=30)
    for p, _ in occurrences(cfg["slots"], now.date() - dt.timedelta(days=1), 3):
        if now < p + grace < min(start, end):
            sleep_until(p + grace)
            check_missing(cfg, dt.datetime.now(KST))

    if start > end:        # 한 번에 다 못 기다리면 자기 자신을 다시 켜서 이어 기다린다
        sleep_until(end)
        gh("workflow", "run", "shorts-timer.yml", "-f", f"after={args.after}")
        print("이어서 기다릴 실행을 켰습니다.")
        return 0
    sleep_until(start)
    try:
        gh("workflow", "run", "shorts.yml", "-f", f"slot={name}", "-f", f"date={post:%Y-%m-%d}", "-f", "upload=true")
        print(f"회차 실행 요청: {name} {post:%Y-%m-%d}", flush=True)
    except subprocess.CalledProcessError as ex:
        notify(f"⚠️ 쇼츠 {slot['title']} 편을 켜지 못했어요: {ex.stderr[:200]}")
    finally:               # 이번 회차를 못 켰어도 사슬은 이어 간다
        gh("workflow", "run", "shorts-timer.yml", "-f", f"after={post.isoformat()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
