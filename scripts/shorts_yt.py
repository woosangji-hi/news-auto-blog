"""유튜브 공용: 토큰, Data API, Analytics API, 재생목록 찾기."""
from __future__ import annotations

import os
import time

import requests

DATA = "https://www.googleapis.com/youtube/v3"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
S_UPLOAD = "https://www.googleapis.com/auth/youtube.upload"
S_MANAGE = "https://www.googleapis.com/auth/youtube.force-ssl"       # 재생목록·댓글
S_ANALYTICS = "https://www.googleapis.com/auth/yt-analytics.readonly"
SCOPES = [S_UPLOAD, S_MANAGE, S_ANALYTICS]


def token() -> tuple[str, set[str]]:
    """(접근 토큰, 허용된 권한). 새 권한은 shorts_youtube_auth.py 로 다시 동의해야 생긴다."""
    need = {k: os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")}
    missing = [k for k, v in need.items() if not v]
    if missing:
        raise RuntimeError(f"환경변수 {', '.join(missing)} 가 없습니다")
    r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "client_id": need["YT_CLIENT_ID"], "client_secret": need["YT_CLIENT_SECRET"],
        "refresh_token": need["YT_REFRESH_TOKEN"], "grant_type": "refresh_token"})
    if r.status_code != 200:
        raise RuntimeError(f"유튜브 토큰 갱신 실패 {r.status_code}: {r.text[:300]} "
                           "(OAuth 동의화면이 '테스트' 상태면 7일마다 만료 → '프로덕션'으로 바꾸고 다시 발급)")
    j = r.json()
    return j["access_token"], set(j.get("scope", "").split())


def call(access: str, method: str, url: str, **kw) -> dict:
    for i in range(4 if method == "GET" else 1):      # 읽기만 다시 시도 (쓰기는 두 번 될 수 있어 부르는 쪽이 확인 후 재시도)
        if i:
            time.sleep(3 * i)
        r = requests.request(method, url, headers={"Authorization": f"Bearer {access}"}, timeout=30, **kw)
        if r.status_code < 500 and r.status_code != 429:
            break
    if r.status_code != 200:
        raise RuntimeError(f"{url.rsplit('/', 1)[-1]} {r.status_code}: {r.text[:300]}")
    return r.json()


def report(access: str, start: str, end: str, metrics: str, **params) -> list[dict]:
    """Analytics 조회 → [{열 이름: 값}]"""
    j = call(access, "GET", ANALYTICS, params={"ids": "channel==MINE", "startDate": start, "endDate": end,
                                               "metrics": metrics, **params})
    cols = [h["name"] for h in j.get("columnHeaders", [])]
    return [dict(zip(cols, row)) for row in j.get("rows") or []]


def playlist_id(access: str, title: str, description: str = "") -> str:
    """같은 이름의 내 재생목록을 찾고, 없으면 공개로 만든다."""
    page = ""
    while True:
        j = call(access, "GET", f"{DATA}/playlists",
                 params={"part": "snippet", "mine": "true", "maxResults": 50, **({"pageToken": page} if page else {})})
        for p in j.get("items", []):
            if p["snippet"]["title"] == title:
                return p["id"]
        page = j.get("nextPageToken", "")
        if not page:
            break
    return call(access, "POST", f"{DATA}/playlists", params={"part": "snippet,status"},
                json={"snippet": {"title": title, "description": description, "defaultLanguage": "ko"},
                      "status": {"privacyStatus": "public"}})["id"]
