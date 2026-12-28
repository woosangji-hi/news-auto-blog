#!/usr/bin/env python3
"""업로드 직후: 재생목록에 넣고 질문 댓글을 단다.  python scripts/shorts_after.py --dir data/shorts/<stamp>

권한이 없거나 실패해도 발행에는 영향이 없다 (항상 0 으로 끝남). 댓글 고정은 사람이 한다 (주간 리포트가 알려 줌).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shorts_extras as extras  # noqa: E402
import shorts_yt as yt  # noqa: E402
from common import ROOT, load_yaml  # noqa: E402


def retry(what: str, fn, tries: int = 4, pause: int = 20) -> bool:
    """방금 올린 영상은 잠깐 찾지 못할 수 있어 몇 번 다시 시도한다."""
    for i in range(tries):
        try:
            fn()
            print(f"[OK] {what}")
            return True
        except Exception as e:
            print(f"[{what}] {i + 1}번째 실패: {e}")
            if i < tries - 1:
                time.sleep(pause)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    args = ap.parse_args()
    base = Path(args.dir)
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    data, script, up = (json.loads((base / f).read_text(encoding="utf-8")) for f in ("data.json", "script.json", "upload.json"))
    vid = (up.get("youtube") or {}).get("id")
    if not vid:
        return 0
    try:
        access, scopes = yt.token()
    except Exception as e:
        print(f"[건너뜀] {e}")
        return 0
    if yt.S_MANAGE not in scopes:
        print("[건너뜀] 재생목록·댓글 권한 없음 → docs/쇼츠-권한-다시받기.md")
        return 0
    title = cfg["slots"][data["slot"]].get("playlist")
    if title:
        def add():
            pid = yt.playlist_id(access, title, cfg["playlist_description"])
            yt.call(access, "POST", f"{yt.DATA}/playlistItems", params={"part": "snippet"},
                    json={"snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": vid}}})
        retry("재생목록 추가", add)
    text = extras.comment(data, script, cfg)
    # 댓글은 응답만 못 받고 실제로는 달렸을 수 있어, 다시 달기 전에 이미 있는지 확인한다
    mine = {"part": "snippet", "videoId": vid, "maxResults": 20}

    def post():
        have = yt.call(access, "GET", f"{yt.DATA}/commentThreads", params=mine).get("items", [])
        if any(c["snippet"]["topLevelComment"]["snippet"].get("textOriginal", "") == text for c in have):
            return
        yt.call(access, "POST", f"{yt.DATA}/commentThreads", params={"part": "snippet"},
                json={"snippet": {"videoId": vid, "topLevelComment": {"snippet": {"textOriginal": text}}}})
    retry("질문 댓글", post)
    return 0


if __name__ == "__main__":
    sys.exit(main())
