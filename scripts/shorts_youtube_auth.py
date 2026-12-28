#!/usr/bin/env python3
"""유튜브 업로드 권한(리프레시 토큰)을 한 번 발급받는 도우미 — 내 PC에서 한 번만 실행.

  1) Google Cloud 콘솔에서 'OAuth 클라이언트 ID (데스크톱 앱)'을 만들고 클라이언트 ID·보안 비밀을 .env 에 적는다
       YT_CLIENT_ID=...
       YT_CLIENT_SECRET=...
  2) python scripts/shorts_youtube_auth.py
  3) 열리는 브라우저에서 '쇼츠를 올릴 채널'의 구글 계정으로 로그인 → 허용
  4) .env 에 YT_REFRESH_TOKEN 이 저장된다 → 같은 값을 GitHub 저장소 Secrets 에도 등록

토큰 값은 화면에 출력하지 않고 .env 파일에만 적는다 (.env 는 git 에 올라가지 않음).
"""
from __future__ import annotations

import http.server
import os
import secrets
import socket
import sys
import urllib.parse
import webbrowser
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
try:
    from dotenv import load_dotenv, set_key

    load_dotenv(ENV)
except ImportError:
    raise SystemExit("python-dotenv 가 필요합니다: pip install python-dotenv")

from shorts_yt import SCOPES  # noqa: E402  업로드 + 재생목록·댓글 + 지표 읽기

SCOPE = " ".join(SCOPES)


def main() -> int:
    cid, csec = os.getenv("YT_CLIENT_ID"), os.getenv("YT_CLIENT_SECRET")
    if not cid or not csec:
        print(".env 에 YT_CLIENT_ID, YT_CLIENT_SECRET 을 먼저 적어 주세요 (쇼츠가이드.md 4단계).")
        return 1
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    redirect = f"http://127.0.0.1:{port}"
    state = secrets.token_urlsafe(16)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state})
    got: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            got.update(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("완료! 이 창을 닫고 터미널로 돌아가세요.".encode("utf-8"))

        def log_message(self, *a):
            pass

    print("브라우저에서 쇼츠를 올릴 채널의 구글 계정으로 로그인하고 '허용'을 눌러 주세요...")
    webbrowser.open(url)
    srv = http.server.HTTPServer(("127.0.0.1", port), H)
    while "code" not in got and "error" not in got:
        srv.handle_request()
    if got.get("state") != state or "code" not in got:
        print(f"인증 실패: {got.get('error', 'state 불일치')}")
        return 1
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "code": got["code"], "client_id": cid, "client_secret": csec, "redirect_uri": redirect,
        "grant_type": "authorization_code"}, timeout=30)
    tok = r.json()
    if "refresh_token" not in tok:
        print(f"리프레시 토큰을 받지 못했습니다: {tok.get('error_description') or tok}")
        return 1
    lacking = [s.rsplit("/", 1)[-1] for s in SCOPES if s not in tok.get("scope", "").split()]
    if lacking:
        print(f"체크하지 않은 권한이 있습니다: {', '.join(lacking)}. 다시 실행해서 모두 체크해 주세요.")
        return 1
    ENV.touch(exist_ok=True)
    set_key(str(ENV), "YT_REFRESH_TOKEN", tok["refresh_token"])
    print(f"저장 완료 → {ENV} 의 YT_REFRESH_TOKEN. 같은 값을 GitHub Secrets 에도 등록하세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
