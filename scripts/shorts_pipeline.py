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


def post_time(now: dt.datetime, hhmm: str) -> dt.datetime:
    return now.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:]), second=0, microsecond=0)


def pick_slot(slots: dict, now: dt.datetime) -> str | None:
    """앞으로 3시간 안(또는 지난 2시간 안)에 올릴 회차."""
    best = None
    for name, s in slots.items():
        diff = (post_time(now, s["post_at"]) - now).total_seconds() / 60
        if -120 <= diff <= 180 and (best is None or abs(diff) < best[0]):
            best = (abs(diff), name)
    return best[1] if best else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", default="auto")
    ap.add_argument("--mock", action="store_true", help="Claude 호출 없이 테스트 대본")
    ap.add_argument("--tts", help="google | openai | silent")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--wait", action="store_true", help="post_at 시각까지 기다렸다가 업로드")
    ap.add_argument("--force", action="store_true", help="요일·휴장 검사 무시")
    args = ap.parse_args()

    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    now = dt.datetime.now(KST)
    slot_name = pick_slot(cfg["slots"], now) if args.slot == "auto" else args.slot
    if slot_name not in cfg["slots"]:
        print(f"지금({now:%H:%M})에 해당하는 회차가 없습니다. --slot 으로 지정: {', '.join(cfg['slots'])}")
        return 0
    slot = cfg["slots"][slot_name]
    print(f"== {slot['title']} ({slot['post_at']} 업로드 목표)")
    if not args.force and now.weekday() not in slot.get("days", range(7)):
        print(f"{'월화수목금토일'[now.weekday()]}요일은 이 회차를 쉽니다.")
        return 0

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
        target = post_time(dt.datetime.now(KST), slot["post_at"])
        wait = (target - dt.datetime.now(KST)).total_seconds()
        if args.wait and 0 < wait < 3 * 3600:
            print(f"{slot['post_at']}까지 {wait / 60:.0f}분 기다렸다가 올립니다...", flush=True)
            time.sleep(wait)
        uploaded = run(["scripts/shorts_upload.py", "--dir", out]) == 0

    print(f"완료 ({'업로드함' if uploaded else '업로드 안 함'}) → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
