#!/usr/bin/env python3
"""올린 영상 한 편의 실험 조건을 저장소 shorts-log 브랜치에 JSON 한 개로 남긴다 (GitHub Actions 전용).

  python scripts/shorts_log.py --dir data/shorts/<stamp> --target 2026-12-28T22:00:00+09:00
저장소가 공개라 조회수·유지율은 적지 않는다. 그 값은 주간 리포트가 Analytics API 에서 바로 읽어 텔레그램으로만 보낸다.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shorts_exp as ex  # noqa: E402
from common import ROOT, load_yaml  # noqa: E402

BRANCH = "shorts-log"


def gh(method: str, path: str, **kw) -> requests.Response:
    return requests.request(method, f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{path}", timeout=30,
                            headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                                     "Accept": "application/vnd.github+json"}, **kw)


def save(rec: dict) -> None:
    if gh("GET", f"git/ref/heads/{BRANCH}").status_code == 404:
        main = gh("GET", "git/ref/heads/main").json()["object"]["sha"]
        gh("POST", "git/refs", json={"ref": f"refs/heads/{BRANCH}", "sha": main}).raise_for_status()
    body = base64.b64encode(json.dumps(rec, ensure_ascii=False, indent=1).encode()).decode()
    path = f"contents/log/{rec['target'][:10]}-{rec['slot']}-{rec['video_id']}.json"
    gh("PUT", path, json={"message": f"log: {rec['target'][:10]} {rec['slot']}", "branch": BRANCH, "content": body}).raise_for_status()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--target", required=True)
    args = ap.parse_args()
    base = Path(args.dir)
    read = lambda n: json.loads((base / n).read_text(encoding="utf-8"))  # noqa: E731
    up = read("upload.json")
    yt = up.get("youtube") or {}
    if not yt.get("ok"):
        return 0
    rec = {"video_id": yt["id"], "uploaded_at": up["at"],
           **ex.record(read("data.json"), read("script.json"), read("render.json"), load_yaml(ROOT / "config" / "shorts.yaml"),
                       dt.datetime.fromisoformat(args.target), ex.config())}
    print(json.dumps(rec, ensure_ascii=False))
    if os.getenv("GITHUB_TOKEN") and os.getenv("GITHUB_REPOSITORY"):
        save(rec)
    return 0


if __name__ == "__main__":
    sys.exit(main())
