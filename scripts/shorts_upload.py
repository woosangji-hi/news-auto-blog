#!/usr/bin/env python3
"""완성된 쇼츠(video.mp4)를 유튜브 쇼츠 · 인스타그램 릴스 · 틱톡에 올린다.

  python scripts/shorts_upload.py --dir data/shorts/<stamp>                  # shorts.yaml 에서 켜 둔 곳만
  python scripts/shorts_upload.py --dir ... --only youtube --privacy private # 한 곳만, 비공개로 시험

필요한 비밀값 (GitHub Secrets 또는 .env) — 발급 방법은 쇼츠가이드.md
  유튜브   : YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN   (scripts/shorts_youtube_auth.py 로 한 번 발급)
  인스타   : IG_USER_ID, IG_ACCESS_TOKEN                         (Instagram 로그인 API, 장기 토큰 60일)
  틱톡     : TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET, TIKTOK_REFRESH_TOKEN

한 곳이 실패해도 나머지는 계속 올린다. 결과는 같은 폴더의 upload.json 에 남는다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shorts_yt as yt  # noqa: E402
from common import KST, ROOT, load_yaml  # noqa: E402

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass


def env(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(f"환경변수 {name} 가 없습니다")
    return v


def caption(script: dict, cfg: dict, limit: int = 2000) -> str:
    tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in script.get("hashtags", []))
    head = "\n".join(x for x in (script.get("seo_line") or script["title"], script.get("description", "")) if x)
    more = f"\n\n{script['playlist_line']}" if script.get("playlist_line") else ""
    text = f"{head}{more}\n\n{cfg.get('disclaimer', '')}\n\n{tags}"
    return text[:limit]


# ── 유튜브 ────────────────────────────────────────────
def youtube(video: Path, script: dict, cfg: dict, privacy: str | None) -> dict:
    c = cfg["upload"]["youtube"]
    access, scopes = yt.token()
    name = cfg["slots"].get(script.get("slot"), {}).get("playlist")
    if name and yt.S_MANAGE in scopes:       # 설명란에 같은 회차 모음 링크. 실패해도 업로드는 계속
        try:
            pid = yt.playlist_id(access, name, cfg["playlist_description"])
            script = {**script, "playlist_line": f"{name} 모아 보기: https://www.youtube.com/playlist?list={pid}"}
        except Exception as ex:
            print(f"[재생목록 링크 생략] {ex}")
    title = script["title"][:90] + " #shorts"
    body = {
        "snippet": {"title": title, "description": caption(script, cfg, 4800),
                    "tags": (script.get("tags") or [t.lstrip("#") for t in script.get("hashtags", [])])[:15],
                    "categoryId": c.get("category_id", "25"), "defaultLanguage": "ko", "defaultAudioLanguage": "ko"},
        "status": {"privacyStatus": privacy or c.get("privacy", "public"),
                   "selfDeclaredMadeForKids": bool(c.get("made_for_kids", False)),
                   "containsSyntheticMedia": bool(c.get("contains_synthetic_media", False))},
    }
    size = video.stat().st_size
    for i in range(3):      # 영상을 보내기 전 단계라 다시 해도 중복으로 올라가지 않는다
        init = requests.post("https://www.googleapis.com/upload/youtube/v3/videos",
                             params={"uploadType": "resumable", "part": "snippet,status"},
                             headers={"Authorization": f"Bearer {access}", "Content-Type": "application/json; charset=UTF-8",
                                      "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                             data=json.dumps(body), timeout=60)
        if init.status_code < 500:
            break
        time.sleep(10 * (i + 1))
    if init.status_code != 200:
        raise RuntimeError(f"유튜브 업로드 시작 실패 {init.status_code}: {init.text[:400]}")
    with open(video, "rb") as f:
        put = requests.put(init.headers["Location"], data=f,
                           headers={"Authorization": f"Bearer {access}", "Content-Type": "video/mp4"}, timeout=600)
    if put.status_code not in (200, 201):
        raise RuntimeError(f"유튜브 업로드 실패 {put.status_code}: {put.text[:400]}")
    vid = put.json()["id"]
    st = put.json().get("status", {})
    return {"id": vid, "url": f"https://youtube.com/shorts/{vid}", "privacy": st.get("privacyStatus"),
            "note": "API 프로젝트 감사 전이면 YouTube가 비공개로 잠급니다" if st.get("privacyStatus") == "private" else ""}


# ── 인스타그램 릴스 ─────────────────────────────────────
def instagram(video: Path, script: dict, cfg: dict, privacy: str | None) -> dict:
    c = cfg["upload"]["instagram"]
    ver, uid, token = c.get("api_version", "v23.0"), env("IG_USER_ID"), env("IG_ACCESS_TOKEN")
    g = f"https://graph.instagram.com/{ver}"
    r = requests.post(f"{g}/{uid}/media", data={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption(script, cfg, 2200),
        "share_to_feed": "true" if c.get("share_to_feed", True) else "false", "access_token": token}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"인스타 컨테이너 생성 실패 {r.status_code}: {r.text[:400]}")
    cid = r.json()["id"]
    size = video.stat().st_size
    with open(video, "rb") as f:
        up = requests.post(f"https://rupload.facebook.com/ig-api-upload/{ver}/{cid}", data=f, timeout=600,
                           headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)})
    if up.status_code != 200:
        raise RuntimeError(f"인스타 영상 전송 실패 {up.status_code}: {up.text[:400]}")
    for _ in range(60):  # 최대 10분 처리 대기
        s = requests.get(f"{g}/{cid}", params={"fields": "status_code,status", "access_token": token}, timeout=30).json()
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"인스타 처리 실패: {s}")
        time.sleep(10)
    else:
        raise RuntimeError("인스타 처리 시간 초과")
    pub = requests.post(f"{g}/{uid}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=60)
    if pub.status_code != 200:
        raise RuntimeError(f"인스타 게시 실패 {pub.status_code}: {pub.text[:400]}")
    mid = pub.json()["id"]
    link = requests.get(f"{g}/{mid}", params={"fields": "permalink", "access_token": token}, timeout=30).json()
    return {"id": mid, "url": link.get("permalink", "")}


# ── 틱톡 ─────────────────────────────────────────────
def tiktok(video: Path, script: dict, cfg: dict, privacy: str | None) -> dict:
    c = cfg["upload"]["tiktok"]
    tok = requests.post("https://open.tiktokapis.com/v2/oauth/token/", timeout=30,
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                        data={"client_key": env("TIKTOK_CLIENT_KEY"), "client_secret": env("TIKTOK_CLIENT_SECRET"),
                              "grant_type": "refresh_token", "refresh_token": env("TIKTOK_REFRESH_TOKEN")}).json()
    if "access_token" not in tok:
        raise RuntimeError(f"틱톡 토큰 갱신 실패: {tok}")
    h = {"Authorization": f"Bearer {tok['access_token']}", "Content-Type": "application/json; charset=UTF-8"}
    api = "https://open.tiktokapis.com/v2/post/publish"
    info = requests.post(f"{api}/creator_info/query/", headers=h, timeout=30).json()
    options = (info.get("data") or {}).get("privacy_level_options", [])
    want = privacy or c.get("privacy", "SELF_ONLY")
    level = want if want in options else ("SELF_ONLY" if "SELF_ONLY" in options else (options or ["SELF_ONLY"])[0])
    size = video.stat().st_size
    init = requests.post(f"{api}/video/init/", headers=h, timeout=60, json={
        "post_info": {"title": caption(script, cfg, 2000), "privacy_level": level, "disable_duet": False,
                      "disable_comment": False, "disable_stitch": False, "is_aigc": bool(c.get("is_aigc", True))},
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": size, "total_chunk_count": 1}}).json()
    if (init.get("error") or {}).get("code") not in (None, "ok"):
        raise RuntimeError(f"틱톡 업로드 시작 실패: {init['error']}")
    pid, url = init["data"]["publish_id"], init["data"]["upload_url"]
    with open(video, "rb") as f:
        put = requests.put(url, data=f, timeout=600, headers={
            "Content-Type": "video/mp4", "Content-Length": str(size), "Content-Range": f"bytes 0-{size - 1}/{size}"})
    if put.status_code not in (200, 201):
        raise RuntimeError(f"틱톡 영상 전송 실패 {put.status_code}: {put.text[:300]}")
    status = {}
    for _ in range(40):
        status = requests.post(f"{api}/status/fetch/", headers=h, json={"publish_id": pid}, timeout=30).json()
        st = (status.get("data") or {}).get("status")
        if st in ("PUBLISH_COMPLETE", "FAILED"):
            break
        time.sleep(8)
    st = (status.get("data") or {}).get("status")
    if st == "FAILED":
        raise RuntimeError(f"틱톡 게시 실패: {status}")
    return {"publish_id": pid, "status": st, "privacy": level}


PLATFORMS = {"youtube": youtube, "instagram": instagram, "tiktok": tiktok}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--only", choices=list(PLATFORMS))
    ap.add_argument("--privacy", help="이번만 공개 범위 바꾸기 (youtube: private/unlisted/public, tiktok: SELF_ONLY 등)")
    args = ap.parse_args()
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    base = Path(args.dir)
    video = base / "video.mp4"
    script = json.loads((base / "script.json").read_text(encoding="utf-8"))
    targets = [args.only] if args.only else [p for p in PLATFORMS if cfg["upload"].get(p, {}).get("enabled")]
    if not targets:
        print("켜진 업로드 대상이 없습니다 (config/shorts.yaml upload.*.enabled). 영상만 만들고 끝냅니다.")
        return 0
    results, failed = {}, 0
    for p in targets:
        try:
            results[p] = {"ok": True, **PLATFORMS[p](video, script, cfg, args.privacy)}
            print(f"[OK] {p}: {results[p]}")
        except Exception as ex:
            failed += 1
            results[p] = {"ok": False, "error": str(ex)[:500]}
            print(f"[실패] {p}: {ex}")
    results["at"] = dt.datetime.now(KST).isoformat()
    (base / "upload.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if failed == len(targets) else 0


if __name__ == "__main__":
    sys.exit(main())
