#!/usr/bin/env python3
"""증시 브리핑 쇼츠 한 회차: 수집 → 대본 → 음성 → 영상 → (목표 시각까지 대기) → 업로드

  python scripts/shorts_pipeline.py                         # 지금 시각에 맞는 회차 (다가오는 post_at 기준)
  python scripts/shorts_pipeline.py --slot kr_close         # 회차 지정
  python scripts/shorts_pipeline.py --slot us_pre --mock --tts silent --no-upload   # 키 없이 영상만 시험
  python scripts/shorts_pipeline.py --wait                  # 영상 완성 후 post_at 까지 기다렸다가 업로드 (GitHub Actions)

결과 폴더: data/shorts/<날짜-시각>-<회차>/  (video.mp4, cover.png, script.json, upload.json …)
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

PY = sys.executable


def run(args: list) -> int:
    print("$", " ".join(str(a) for a in args[1:3]), flush=True)
    return subprocess.run([PY, *map(str, args)], cwd=ROOT).returncode


def leave_marker(key: str) -> None:
    """워크플로가 이 이름으로 표식(아티팩트)을 남긴다: posted-… 올림 / skipped-… 휴장이라 쉼"""
    d = ROOT / "data" / "shorts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "posted_key.txt").write_text(key, encoding="utf-8")


def too_late(slot: dict, cfg: dict, target: dt.datetime, now: dt.datetime) -> bool:
    """신선도: 목표 시각보다 이만큼 늦으면 올리지 않는다 (프리장 30분, 종가·일정 회차는 더 길게)."""
    return now > target + dt.timedelta(minutes=slot.get("late_max_min", cfg["schedule"]["late_max_min"]))


def stale(slot: dict, cfg: dict, fetched_at: str, now: dt.datetime) -> bool:
    """실시간 시세 회차에서 시세를 받은 지 오래됐으면 True → 처음부터 다시 만든다."""
    age = now - dt.datetime.fromisoformat(fetched_at)
    return slot.get("data_mode") == "live" and age > dt.timedelta(minutes=cfg["schedule"]["live_max_age_min"])


def post_time(now: dt.datetime, hhmm: str) -> dt.datetime:
    return now.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:]), second=0, microsecond=0)


# GitHub 예약 실행은 몇 시간씩 늦을 때가 있어 회차마다 예비 실행을 2~3번 걸어 둔다 (shorts.yml).
# 목표 시각 100분 전부터 3시간 뒤까지 시작한 실행을 그 회차로 본다. 먼저 올린 실행이 표식을 남기면 나머지는 건너뛴다.
EARLY_MIN, LATE_MIN = 100, 180
TOO_LATE, RETRY, UPLOAD_FAILED = 3, 4, 5   # 종료 코드: 너무 늦어 포기 / 시세가 오래돼 바로 다시 만들기 / 업로드 실패


def pick_slot(slots: dict, now: dt.datetime) -> str | None:
    """목표 시각 100분 전 ~ 3시간 뒤 사이에 있는 회차."""
    best = None
    for name, s in slots.items():
        if now.weekday() not in s.get("days", range(7)):  # 같은 시각 회차가 둘(월요일 08:00 = 이번 주 일정)이면 요일로 구분
            continue
        diff = (post_time(now, s["post_at"]) - now).total_seconds() / 60
        if -LATE_MIN <= diff <= EARLY_MIN and (best is None or abs(diff) < best[0]):
            best = (abs(diff), name)
    return best[1] if best else None


def posted_key(now: dt.datetime, slot_name: str) -> str:
    return f"posted-{now:%Y%m%d}-{slot_name}"


def already_posted(key: str) -> bool:
    """GitHub Actions 에서: 같은 날 같은 회차를 이미 올렸는지 (업로드 성공 때 남기는 아티팩트 이름으로 확인)."""
    token, repo = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_REPOSITORY")
    if not token or not repo:
        return False
    import requests

    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/actions/artifacts", params={"name": key},
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}, timeout=20)
        r.raise_for_status()
        return any(not a.get("expired") for a in r.json().get("artifacts", []))
    except Exception as ex:  # 확인 실패 시엔 올리는 쪽으로 (놓치는 것보다 낫다)
        print(f"[WARN] 업로드 기록 확인 실패: {ex}")
        return False


def attempt() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", default="auto")
    ap.add_argument("--mock", action="store_true", help="Claude 호출 없이 테스트 대본")
    ap.add_argument("--tts", help="google | openai | silent")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--wait", action="store_true", help="post_at 시각까지 기다렸다가 업로드")
    ap.add_argument("--force", action="store_true", help="요일·휴장 검사 무시")
    ap.add_argument("--wait-start", action="store_true",
                    help="post_at − lead_min 까지 기다렸다가 만들기 시작")
    ap.add_argument("--date", default="", help="회차 날짜 YYYY-MM-DD (예약 사슬이 넣어 줌. 자정을 넘겨 시작해도 날짜가 밀리지 않게)")
    args = ap.parse_args()

    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    now = dt.datetime.now(KST)
    slot_name = pick_slot(cfg["slots"], now) if args.slot == "auto" else args.slot
    if slot_name not in cfg["slots"]:
        print(f"지금({now:%H:%M})에 해당하는 회차가 없습니다. --slot 으로 지정: {', '.join(cfg['slots'])}")
        return 0
    slot = cfg["slots"][slot_name]
    day = dt.date.fromisoformat(args.date) if args.date else now.date()
    target = dt.datetime.combine(day, dt.time(*map(int, slot["post_at"].split(":"))), KST)
    print(f"== {slot['title']} ({target:%m/%d %H:%M} 업로드 목표)")
    if not args.no_upload and os.getenv("SHORTS_STOP", "").strip() in ("1", "true", "on"):
        print("중단 스위치(SHORTS_STOP)가 켜져 있어 올리지 않습니다.")
        return 0
    if not args.force and day.weekday() not in slot.get("days", range(7)):
        print(f"{'월화수목금토일'[day.weekday()]}요일은 이 회차를 쉽니다.")
        return 0

    key = posted_key(target, slot_name)
    if not args.force and not args.no_upload and already_posted(key):
        print(f"오늘 이 회차는 이미 올렸습니다 ({key}) → 건너뜀")
        return 0

    # 타이머 방식: 예약은 몇 시간 일찍 깨우기만 하고, 여기서 '만들기 시작 시각'(post_at − lead_min)까지 잔다.
    # GitHub 예약이 몇 시간 늦게 시작해도 정시에 올라간다.
    if args.wait_start:
        start = target - dt.timedelta(minutes=slot.get("lead_min", 15))
        if too_late(slot, cfg, target, now):
            print(f"목표 시각 {target:%m/%d %H:%M} 보다 너무 늦어 만들지 않습니다.")
            return TOO_LATE
        sleep_s = (start - now).total_seconds()
        if sleep_s > 5.5 * 3600:      # 작업 제한 시간을 넘겨 취소되느니 바로 끝낸다
            print(f"시작까지 {sleep_s / 3600:.1f}시간 남아 끝냅니다 (예약은 shorts-timer 가 맡음)")
            return 0
        if sleep_s > 0:
            print(f"{start:%H:%M} 까지 {sleep_s / 60:.0f}분 기다렸다가 만들기 시작합니다...", flush=True)
            time.sleep(sleep_s)
            if not args.no_upload and already_posted(key):
                print(f"기다리는 동안 다른 실행이 이미 올렸습니다 ({key}) → 건너뜀")
                return 0
        now = dt.datetime.now(KST)

    # 종가 확정 확인 (16시 한국장 회차): 몇 분 간격으로 두 번 받은 값이 같아질 때까지 기다린다
    settle = slot.get("settle")
    if settle and not args.mock:
        from shorts_data import wait_settled

        expect = now.date() - dt.timedelta(days=1 if slot.get("expect_date") == "yesterday" else 0)
        # 화면에 나올 수 있는 한국 종목은 모두 15:30 종가가 들어올 때까지 기다린다 (현대차 12/21 동시호가 전 값 사용 사고)
        syms = list(dict.fromkeys(settle["symbols"] + [s["sym"] for s in slot.get("symbols", [])
                                                       if s["sym"].endswith((".KS", ".KQ"))]))
        state = wait_settled(syms, expect.isoformat(), settle.get("interval_sec", 150),
                             settle.get("max_wait_min", 15), close_time=settle.get("close_time", ""))
        if state == "holiday" and not args.force:
            print(f"오늘({expect}) 시세가 끝까지 없어 휴장으로 보고 건너뜁니다.")
            leave_marker(key.replace("posted-", "skipped-"))
            return 0
        if state == "unsettled" and not args.force:
            # 실패로 끝내면 예비 타이머가 조금 뒤 다시 시도한다 (틀린 숫자로 올리지 않기 위해)
            print("종가가 아직 확정되지 않아 이번 시도는 중단합니다 → 잠시 뒤 다시 시도")
            return 1
        now = dt.datetime.now(KST)

    out = ROOT / "data" / "shorts" / f"{now:%Y-%m-%d-%H%M}-{slot_name}"
    out.mkdir(parents=True, exist_ok=True)
    rc = run(["scripts/shorts_data.py", "--slot", slot_name, "--out", out / "data.json"])
    if rc != 0:
        print("시세를 충분히 받지 못해 중단합니다.")
        return 1

    # 휴장 확인: 기준 종목의 마지막 거래일이 기대한 날짜(오늘/어제)가 아니면 새 장이 없었던 것
    data = json.loads((out / "data.json").read_text(encoding="utf-8"))
    fs = slot.get("freshness_symbol")
    ref = next((q for q in data["quotes"] if q["sym"] == fs), None) if fs else None
    if ref and not args.force:
        expect = now.date() - dt.timedelta(days=1 if slot.get("expect_date") == "yesterday" else 0)
        if ref["date"] != expect.isoformat():
            print(f"{ref['name']} 마지막 거래일 {ref['date']} ≠ {expect} → 휴장으로 보고 건너뜀 (--force 로 무시)")
            leave_marker(key.replace("posted-", "skipped-"))
            return 0

    script_args = ["scripts/shorts_script.py", "--data", out / "data.json", "--out", out / "script.json"]
    if args.mock:
        script_args.append("--mock")
    if run(script_args) != 0:
        return 1
    tts_args = ["scripts/shorts_tts.py", "--script", out / "script.json", "--out-dir", out / "audio"]
    if args.tts:
        tts_args += ["--provider", args.tts]
    if run(tts_args) != 0:
        return 1
    if run(["scripts/shorts_render.py", "--dir", out]) != 0:
        return 1

    script = json.loads((out / "script.json").read_text(encoding="utf-8"))
    print(f"영상 완성: {out / 'video.mp4'}\n제목: {script['title']}\n대본 비용: ${script.get('cost_usd', 0):.4f}")

    if args.no_upload:
        uploaded = False
    else:
        wait = (target - dt.datetime.now(KST)).total_seconds()
        if args.wait and 0 < wait < 3 * 3600:
            print(f"{slot['post_at']}까지 {wait / 60:.0f}분 기다렸다가 올립니다...", flush=True)
            time.sleep(wait)
        if args.wait and not args.force:
            now = dt.datetime.now(KST)
            if too_late(slot, cfg, target, now):
                print(f"완성이 늦어 올리지 않습니다 ({now:%H:%M}, 목표 {target:%H:%M})")
                return TOO_LATE
            if stale(slot, cfg, data["fetched_at"], now):
                print("시세를 받은 지 오래돼 다시 만듭니다.")
                return RETRY
        uploaded = run(["scripts/shorts_upload.py", "--dir", out]) == 0
        if uploaded:  # 예비 실행이 같은 회차를 또 올리지 않도록 표식 (워크플로가 이 이름으로 아티팩트를 남김)
            leave_marker(key)
            run(["scripts/shorts_after.py", "--dir", out])          # 재생목록·질문 댓글
            run(["scripts/shorts_log.py", "--dir", out, "--target", target.isoformat()])   # 실패해도 발행엔 영향 없음

    print(f"완료 ({'업로드함' if uploaded else '업로드 안 함'}) → {out.relative_to(ROOT)}")
    if not args.no_upload and not uploaded:
        print("업로드 실패 (중복 발행 위험이 있어 자동으로 다시 올리지 않음)")
        return UPLOAD_FAILED
    return 0


def main() -> int:
    """정식 발행(--wait)은 실패하면 몇 분 뒤 다시 시도한다 (종가 속보 불일치, 일시적인 접속 오류 등)."""
    tries = 4 if "--wait" in sys.argv else 1
    for i in range(tries):
        rc = attempt()
        if rc in (0, TOO_LATE, UPLOAD_FAILED) or i == tries - 1:
            break
        pause = 0 if rc == RETRY else 180
        print(f"[재시도] {i + 1}/{tries - 1} — {pause}초 뒤 다시 만듭니다", flush=True)
        time.sleep(pause)
    return rc


if __name__ == "__main__":
    sys.exit(main())
