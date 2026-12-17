#!/usr/bin/env python3
"""대본(script.json) 장면별 나레이션 → WAV 음성 파일.

  python scripts/shorts_tts.py --script data/shorts/<stamp>/script.json --out-dir data/shorts/<stamp>/audio
  python scripts/shorts_tts.py ... --provider silent    # 키 없이 무음으로 테스트

제공자 (config/shorts.yaml 의 tts.provider)
  google : Google Cloud Text-to-Speech, Chirp 3 HD 한국어 음성. 매월 100만 자 무료 → 이 용도(월 3만 자 안팎)는 사실상 0원.
           환경변수 GOOGLE_TTS_API_KEY
  openai : OpenAI gpt-4o-mini-tts. 말투 지시(instructions) 가능. 1분에 약 2센트. 환경변수 OPENAI_API_KEY
  silent : 무음 (글자 수로 길이 추정) — 영상 레이아웃 테스트용
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import struct
import sys
import wave
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, load_yaml  # noqa: E402

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

RATE = 24000


DIGITS = "영일이삼사오육칠팔구"


def _under_10000(n: int) -> str:
    """0~9999 → '천삼백이십오' (일천·일백·일십은 천·백·십으로)."""
    out = ""
    for unit_val, unit in ((1000, "천"), (100, "백"), (10, "십"), (1, "")):
        d = n // unit_val % 10
        if d:
            out += ("" if d == 1 and unit else DIGITS[d]) + unit
    return out


def korean_number(n: int) -> str:
    """정수를 한국어 단위로: 1325 → '천삼백이십오', 191700 → '십구만 천칠백', 5221 → '오천이백이십일'."""
    if n == 0:
        return "영"
    parts = []
    for unit in ("", "만", "억", "조"):
        n, chunk = divmod(n, 10000)
        if chunk:
            word = _under_10000(chunk)
            parts.append(("" if unit == "만" and chunk == 1 else word) + unit)
        if n == 0:
            break
    return " ".join(reversed(parts))


def _read_number(m: re.Match) -> str:
    whole, frac = m.group(1).replace(",", ""), m.group(2)
    text = korean_number(int(whole))
    if frac:
        text += " 점 " + "".join(DIGITS[int(c)] for c in frac)
    return text


def speakable(text: str) -> str:
    """TTS가 어색하게 읽는 기호·큰 숫자를 말로 바꾼다.
    1,325원 → '천삼백이십오원', 191,700원 → '십구만 천칠백원', 5,221선 → '오천이백이십일선'.
    천 단위 이상(쉼표가 있거나 네 자리 이상)인 숫자만 바꾸고, '3대'·'4시' 같은 작은 수는 TTS 에 맡긴다."""
    t = text.replace("원·달러", "원달러").replace("·", ", ").replace("S&P 500", "S&P500").replace("S&P", "S앤P").replace("%p", "%포인트")
    # 4배 → '네 배' (TTS 가 '사 배'로 읽지 않게). 소수 배수(3.3배)는 그대로
    t = re.sub(r"(?<![\d.,])(\d|10)배", lambda m: {"1": "한", "2": "두", "3": "세", "4": "네", "5": "다섯", "6": "여섯", "7": "일곱",
                                                   "8": "여덟", "9": "아홉", "10": "열"}.get(m.group(1), m.group(1)) + " 배", t)
    t = re.sub(r"(?<![\w.])([+-])(\d)", lambda m: ("플러스 " if m.group(1) == "+" else "마이너스 ") + m.group(2), t)
    # 지수 이름에 붙은 숫자는 한 덩어리로: S&P500 → 'S앤P 오백', 나스닥100 → '나스닥 백', 코스피200 → '코스피 이백'
    t = re.sub(r"(?<=[A-Za-z가-힣])(\d{2,3})(?![\d.,%])", lambda m: " " + korean_number(int(m.group(1))), t)
    t = re.sub(r"(?<![\d.])(\d{1,3}(?:,\d{3})+|\d{4,})(?:\.(\d+))?(?![\d,])", _read_number, t)
    return t


def wav_duration(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / w.getframerate()


def tts_google(text: str, c: dict) -> bytes:
    key = os.getenv("GOOGLE_TTS_API_KEY")
    if not key:
        raise SystemExit("GOOGLE_TTS_API_KEY 가 없습니다 (쇼츠가이드.md 2단계)")
    body = {"input": {"text": text},
            "voice": {"languageCode": "ko-KR", "name": c.get("voice", "ko-KR-Chirp3-HD-Charon")},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": RATE,
                            "speakingRate": c.get("speaking_rate", 1.0)}}
    r = requests.post("https://texttospeech.googleapis.com/v1/text:synthesize", params={"key": key}, json=body, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Google TTS 오류 {r.status_code}: {r.text[:300]}")
    return base64.b64decode(r.json()["audioContent"])


def tts_openai(text: str, c: dict) -> bytes:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise SystemExit("OPENAI_API_KEY 가 없습니다")
    r = requests.post("https://api.openai.com/v1/audio/speech", headers={"Authorization": f"Bearer {key}"},
                      json={"model": c.get("model", "gpt-4o-mini-tts"), "voice": c.get("voice", "onyx"), "input": text,
                            "instructions": c.get("instructions", ""), "response_format": "wav"}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"OpenAI TTS 오류 {r.status_code}: {r.text[:300]}")
    return r.content


def tts_silent(text: str, c: dict) -> bytes:
    secs = max(1.5, len(re.sub(r"\s", "", text)) / c.get("chars_per_sec", 7.5))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(struct.pack("<h", 0) * int(secs * RATE))
    return buf.getvalue()


PROVIDERS = {"google": tts_google, "openai": tts_openai, "silent": tts_silent}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--provider")
    args = ap.parse_args()
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")["tts"]
    provider = args.provider or os.getenv("SHORTS_TTS") or cfg.get("provider", "google")
    fn = PROVIDERS[provider]
    script = json.loads(Path(args.script).read_text(encoding="utf-8"))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest, chars = [], 0
    for i, s in enumerate(script["scenes"], 1):
        text = speakable(s["narration"])
        chars += len(text)
        audio = fn(text, cfg.get(provider, {}))
        p = out / f"scene-{i:02d}.wav"
        p.write_bytes(audio)
        manifest.append({"file": p.name, "duration": round(wav_duration(audio), 3)})
        print(f"[OK] 장면{i} {manifest[-1]['duration']:.1f}초", file=sys.stderr)
    total = sum(m["duration"] for m in manifest)
    (out / "manifest.json").write_text(json.dumps({"provider": provider, "chars": chars, "total_sec": round(total, 2),
                                                   "scenes": manifest}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"음성 {len(manifest)}개, 총 {total:.1f}초, {chars}자 ({provider})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
