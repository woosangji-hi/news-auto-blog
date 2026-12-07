#!/usr/bin/env python3
"""쇼츠 대본 작성: 수집 데이터(data.json) → Claude API(구조화 출력) → script.json

  python scripts/shorts_script.py --data data/shorts/<stamp>/data.json --out data/shorts/<stamp>/script.json
  python scripts/shorts_script.py --data ... --out ... --mock     # API 호출 없이 테스트용 대본

블로그는 Claude Code(에이전트)로 쓰지만, 쇼츠 대본은 짧고 재료가 정해져 있어 Messages API 한 번 호출이면 충분하다.
→ 회차당 비용이 블로그보다 훨씬 작다 (쇼츠가이드.md 의 비용 표 참고).
검증(숫자·금지어·분량)에 걸리면 오류를 알려 주고 한 번 다시 쓰게 한다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import KST, ROOT, load_yaml  # noqa: E402

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

VISUALS = ["headline", "board", "bars", "schedule", "outro"]   # schedule = 이번 주 일정 목록 (월요일 회차)
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "hook_key", "cover_text", "description", "hashtags", "scenes", "event_labels", "source_ids"],
    "properties": {
        "title": {"type": "string"},
        "hook_key": {"type": "string"},   # 첫 화면에 크게 띄울 주인공 [시세] key ("" = 없음)
        "cover_text": {"type": "string"},
        "description": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "scenes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["narration", "visual", "keys", "headline"],
            "properties": {
                "narration": {"type": "string"},
                "visual": {"type": "string", "enum": VISUALS},
                "keys": {"type": "array", "items": {"type": "string"}},
                "headline": {"type": "string"},
            }}},
        "event_labels": {"type": "array", "items": {  # schedule 화면에 띄울 일정 이름 (한국어)
            "type": "object", "additionalProperties": False, "required": ["key", "label"],
            "properties": {"key": {"type": "string"}, "label": {"type": "string"}}}},
        "source_ids": {"type": "array", "items": {"type": "integer"}},
    },
}
WEEKDAY = "월화수목금토일"


def say_pct(q: dict) -> str:
    """말할 등락률: 화면에 보이는 등락률(소수 둘째 자리)을 소수 첫째 자리로 사사오입.
    예: 화면 -1.15% → "1.2%", -1.39% → "1.4%", +1.45% → "1.5%". 방향(상승/하락)은 따로 말한다."""
    from decimal import ROUND_HALF_UP, Decimal

    return f"{Decimal(f'{abs(q['change_pct']):.2f}').quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"


def say_dir(q: dict) -> str:
    return "보합" if say_pct(q) == "0.0%" else ("상승" if q["change_pct"] > 0 else "하락")


def build_user_message(data: dict, slot_cfg: dict) -> str:
    now = dt.datetime.fromisoformat(data["fetched_at"])
    lines = [f"회차: {data['title']} — {now:%Y년 %m월 %d일}({WEEKDAY[now.weekday()]}) {now:%H:%M} 기준 (한국 시간)",
             f"이 영상은 {slot_cfg['post_at']}에 올라갑니다. 다음 브리핑 안내에 참고하세요: "
             "아침 8시 미국시장, 오후 4시 한국장 마감, 밤 10시 미국 프리장.", "",
             "[시세] (출처: Yahoo Finance. 이 숫자만 사용)",
             f"key | 이름 | 구분 | 현재/종가 | {data.get('change_basis', '전일 대비')} | 말할 등락률(반올림 완료) | 기준일 | 세션"]
    for q in data["quotes"]:
        chg = f"{q['change']:+,.0f}" if abs(q["last"]) >= 1000 else f"{q['change']:+,.2f}"
        lines.append(f"{q['key']} | {q['name']} | {q['group']} | {q['last_text']}{q['unit'] if q['unit'] != '%' else ''} | "
                     f"{q['change_text']} ({chg}) | "
                     f"{'금리라 %포인트로' if q['unit'] == '%' else say_pct(q) + ' ' + say_dir(q)} | {q['date']} | {q['session']}")
    if data.get("events"):
        lines += ["", "[이번 주 일정] (시각은 한국 시간. 출처: Forex Factory 경제일정, Nasdaq 실적일정, 한국 일정은 한국은행 발표·거래소 규칙으로 계산)",
                  "key | 구분 | 한국 시간(kst_text) | 국가 | 원문 이름 | 중요도·발표 시점 | 예상 | 이전"]
        for e in data["events"]:
            if e["kind"] == "kr":
                lines.append(f"{e['key']} | 한국 | {e['kst_text']} | 한국 | {e['name']} | {e.get('importance', '')} | - | -")
            elif e["kind"] == "econ":
                lines.append(f"{e['key']} | 경제 | {e['kst_text']} | {e['country']} | {e['name']} | {e['impact']} | "
                             f"{e['forecast'] or '-'} | {e['previous'] or '-'}")
            else:
                lines.append(f"{e['key']} | 실적 | {e['kst_text']} | 미국 | {e['name']} ({e['symbol']}, 시가총액 {e['market_cap_b']}0억 달러) | "
                             f"{e['when']} | - | -")
    lines += ["", "[헤드라인] (번호 | 시각 | 출처 | 제목)"]
    for i, h in enumerate(data["headlines"], 1):
        lines.append(f"{i} | {h['time']} | {h['source']} | {h['title']}")
    if not data["headlines"]:
        lines.append("(없음 — 이유는 말하지 말고 숫자 중심으로)")
    return "\n".join(lines)


# ── 검증 ─────────────────────────────────────────────
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _num_variants(v: float) -> set[str]:
    a = abs(v)
    out = {f"{a:.0f}", f"{a:.1f}", f"{a:.2f}", f"{int(a)}"}
    if a >= 100:  # "5,200선", "5천" 같은 어림수
        for step in (10, 50, 100, 1000):
            out.add(f"{int(a // step * step)}")
            out.add(f"{int(round(a / step) * step)}")
    return {s.rstrip("0").rstrip(".") if "." in s else s for s in out}


def allowed_numbers(data: dict) -> set[str]:
    ok = {str(i) for i in range(0, 13)}  # "3대 지수", "2가지", 시각 등
    ok |= {"10", "16", "22", "24", "30", "50", "100", "500"}
    for q in data["quotes"]:
        for v in (q["last"], q["prev"], q["change"], q["change_pct"]):
            ok |= _num_variants(v)
        if q["unit"] == "%":  # 금리 변화: bp 와 %포인트
            ok |= _num_variants(q["change"] * 100) | _num_variants(q["change"])
    for e in data.get("events", []):  # 일정의 날짜·시각·예상치·이전치
        ok |= {str(i) for i in range(0, 25)}
        for f in (e["kst_text"], e["name"], e.get("forecast", ""), e.get("previous", "")):
            for n in NUM_RE.findall(f or ""):
                ok |= _num_variants(float(n.replace(",", "")))
    for h in data["headlines"]:
        for n in NUM_RE.findall(h["title"]):
            ok |= _num_variants(float(n.replace(",", "")))
    now = dt.datetime.fromisoformat(data["fetched_at"])
    for d in range(-7, 8):
        day = now + dt.timedelta(days=d)
        ok |= {str(day.month), str(day.day), str(day.year)}
    return ok


def validate(script: dict, data: dict, cfg: dict) -> list[str]:
    errs = []
    keys = {q["key"] for q in data["quotes"]}
    ekeys = {e["key"] for e in data.get("events", [])}
    labels = {x["key"] for x in script.get("event_labels", []) if x.get("label")}
    narr = " ".join(s["narration"] for s in script["scenes"])
    n = len(re.sub(r"\s", "", narr))
    lo, hi = cfg["script"]["target_chars"]
    if not lo * 0.85 <= n <= hi * 1.15:
        errs.append(f"나레이션 분량 {n}자 (목표 {lo}~{hi}자)")
    if not 4 <= len(script["scenes"]) <= 8:
        errs.append(f"장면 수 {len(script['scenes'])}개 (5~7개)")
    for i, s in enumerate(script["scenes"], 1):
        if s["visual"] == "schedule":
            bad = [k for k in s["keys"] if k not in ekeys]
            if bad:
                errs.append(f"장면{i}: 없는 일정 key {bad} (schedule 장면은 E키만)")
            nolabel = [k for k in s["keys"] if k in ekeys and k not in labels]
            if nolabel:
                errs.append(f"장면{i}: event_labels 에 이름이 없는 일정 {nolabel}")
            if len(s["keys"]) > 5:
                errs.append(f"장면{i}: 일정은 한 화면에 5개까지")
        else:
            bad = [k for k in s["keys"] if k not in keys]
            if bad:
                errs.append(f"장면{i}: 없는 시세 key {bad}")
        if s["visual"] in ("board", "bars", "schedule") and not s["keys"]:
            errs.append(f"장면{i}: {s['visual']} 장면인데 keys 가 비어 있음")
    # 도입부·제목: 주인공(hook_key)이 첫 문장과 같아야 하고, 제목은 날짜로 시작하지 않는다
    hk = script.get("hook_key") or ""
    if hk:
        q = next((x for x in data["quotes"] if x["key"] == hk), None)
        if q is None:
            errs.append(f"hook_key '{hk}' 가 [시세]에 없음")
        elif script["scenes"] and q["name"] not in script["scenes"][0]["narration"][:30]:
            errs.append(f"첫 장면은 주인공 '{q['name']}' 이름으로 바로 시작해야 함")
        elif q["name"] not in script["title"][:20]:
            errs.append(f"제목 맨 앞에 주인공 '{q['name']}' 과 등락률을 넣어야 함")
    if re.match(r"\s*\[?\d{1,2}/\d{1,2}", script["title"]):
        errs.append("제목을 날짜로 시작하지 말 것 (날짜는 맨 끝 ' | 회차 날짜' 에)")
    for p in cfg.get("banned_phrases", []):
        if p in narr or p in script["title"]:
            errs.append(f"금지 표현: '{p}'")
    ok = allowed_numbers(data)
    for s in script["scenes"]:
        for m in NUM_RE.findall(s["narration"] + " " + s["headline"]):
            raw = m.replace(",", "")
            norm = raw.rstrip("0").rstrip(".") if "." in raw else raw
            if norm not in ok:
                errs.append(f"근거 없는 숫자 '{m}' — \"{s['narration'][:40]}…\"")
    # 등락률 반올림 확인: 종목 이름 뒤 첫 '숫자%' 가 '말할 등락률' 과 같아야 한다 (1.15% → 1.2%, '1%대' 금지)
    names = [q["name"] for q in data["quotes"]]
    for s in script["scenes"]:
        t = s["narration"]
        if re.search(r"\d\s*%\s*대", t):
            errs.append(f"'~%대' 대신 소수 첫째 자리까지 말하기 — \"{t[:40]}…\"")
        for q in data["quotes"]:
            if q["unit"] == "%":
                continue
            idx = t.find(q["name"])
            if idx < 0:
                continue
            end = min([t.find(n, idx + len(q["name"])) for n in names if t.find(n, idx + len(q["name"])) > 0] + [len(t)])
            m = re.search(r"(\d+(?:\.\d+)?)\s*%(?!\s*포인트)", t[idx:end])
            if m and m.group(1) + "%" != say_pct(q):
                errs.append(f"{q['name']} 등락률은 '{say_pct(q)}'로 말해야 함 (대본: '{m.group(1)}%')")
    # 방향 확인: 이름 바로 뒤 문장에 상승/하락이 반대로 쓰였는지 (간단 검사)
    for q in data["quotes"]:
        for s in script["scenes"]:
            t = s["narration"]
            idx = t.find(q["name"])
            if idx < 0:
                continue
            seg = t[idx: idx + 40]
            if q["change_pct"] < -0.05 and re.search(r"올랐|상승|오름|급등", seg) and not re.search(r"내렸|하락|떨어|급락", seg):
                errs.append(f"{q['name']}은(는) 하락({q['change_text']})인데 상승으로 표현했을 수 있음")
            if q["change_pct"] > 0.05 and re.search(r"내렸|하락|떨어|급락", seg) and not re.search(r"올랐|상승|오름|급등", seg):
                errs.append(f"{q['name']}은(는) 상승({q['change_text']})인데 하락으로 표현했을 수 있음")
    return list(dict.fromkeys(errs))  # 같은 오류 한 번만


# ── Claude 호출 ───────────────────────────────────────
def call_claude(system: str, messages: list, cfg: dict) -> tuple[dict, dict, list]:
    import anthropic

    client = anthropic.Anthropic()
    model = os.getenv("SHORTS_MODEL") or cfg["script"].get("model", "claude-sonnet-5-5")
    kwargs = dict(model=model, max_tokens=16000, system=system, messages=messages,
                  output_config={"effort": cfg["script"].get("effort", "medium"),
                                 "format": {"type": "json_schema", "schema": SCHEMA}})
    try:
        # 안전 분류기가 드물게 거절할 때 다른 모델로 자동 재시도 (서버 측 fallback)
        resp = client.messages.create(**kwargs, extra_headers={"anthropic-beta": "server-side-fallback-2026-07-01"},
                                      extra_body={"fallbacks": "default"})
    except anthropic.BadRequestError as ex:
        print(f"[INFO] fallback 없이 재시도: {ex}", file=sys.stderr)
        resp = client.messages.create(**kwargs)
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude가 이 요청을 거절했습니다 (stop_reason=refusal)")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("출력이 max_tokens 에서 잘렸습니다")
    text = next(b.text for b in resp.content if b.type == "text")
    u = resp.usage
    usage = {"model": resp.model, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens}
    # 응답 블록(thinking 포함)을 그대로 돌려줘야 재작성 요청 때 대화가 끊기지 않는다
    return json.loads(text), usage, resp.content


PRICES = {  # USD / 1M tokens (input, output) — 2026-11 기준
    "claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50),
}


def cost_of(usage: dict) -> float:
    p = next((v for k, v in PRICES.items() if usage["model"].startswith(k)), (2.0, 10.0))
    return usage["input_tokens"] / 1e6 * p[0] + usage["output_tokens"] / 1e6 * p[1]


def mock_script(data: dict) -> dict:
    q = {x["key"]: x for x in data["quotes"]}
    idx = [x for x in data["quotes"] if x["group"] == "index"]
    stk = sorted([x for x in data["quotes"] if x["group"] == "stock"], key=lambda x: -abs(x["change_pct"]))
    mac = [x for x in data["quotes"] if x["group"] == "macro"]
    top = max(idx, key=lambda x: abs(x["change_pct"]))
    word = lambda x: "올랐습니다" if x["change_pct"] >= 0 else "내렸습니다"  # noqa: E731
    pct = lambda x: f"{abs(x['change_pct']):.1f}%"  # noqa: E731
    scenes = [
        {"narration": f"{top['name']}가 {pct(top)} {word(top)}. 오늘 시장 흐름, 50초로 정리합니다.",
         "visual": "headline", "keys": [], "headline": f"{top['name']} {pct(top)} {'상승' if top['change_pct'] >= 0 else '하락'}"},
        {"narration": " ".join(f"{x['name']}는 {pct(x)} {word(x)}." for x in idx[:3]),
         "visual": "board", "keys": [x["key"] for x in idx[:4]], "headline": "주요 지수"},
        {"narration": "이 화면은 API 없이 만든 테스트 대본입니다. 실제 회차에서는 헤드라인을 근거로 움직임의 이유를 설명합니다.",
         "visual": "headline", "keys": [], "headline": "왜 움직였나"},
        {"narration": " ".join(f"{x['name']} {pct(x)} {'상승' if x['change_pct'] >= 0 else '하락'}." for x in stk[:3]),
         "visual": "bars", "keys": [x["key"] for x in stk[:4]], "headline": "눈에 띈 종목"},
        {"narration": " ".join(f"{x['name']}는 {x['last_text']}{'' if x['unit'] == '%' else x['unit']}입니다." for x in mac[:2]),
         "visual": "board", "keys": [x["key"] for x in mac[:3]], "headline": "금리·환율"},
        {"narration": "다음 브리핑에서 이어서 정리해 드릴게요. 구독해 두세요.",
         "visual": "outro", "keys": [], "headline": "구독하고 매일 받아보기"},
    ]
    ev = data.get("events", [])
    labels = []
    if ev:
        econ = [e for e in ev if e["kind"] == "econ"][:4]
        earn = [e for e in ev if e["kind"] == "earnings"][:4]
        labels = [{"key": e["key"], "label": e["name"][:14]} for e in econ + earn]
        sched = []
        if econ:
            sched.append({"narration": "이번 주 주요 경제 일정입니다. 테스트 대본이라 이름은 원문 그대로 보여 줍니다.",
                          "visual": "schedule", "keys": [e["key"] for e in econ], "headline": "이번 주 경제 일정"})
        if earn:
            sched.append({"narration": "주요 기업 실적 발표 일정도 확인해 두세요.",
                          "visual": "schedule", "keys": [e["key"] for e in earn], "headline": "주요 실적 발표"})
        scenes = scenes[:2] + sched + scenes[-1:]
    return {"title": f"[테스트] {top['name']} {pct(top)} | {data['title']}", "hook_key": top["key"], "cover_text": "테스트 대본",
            "description": "테스트용 대본입니다.", "hashtags": ["증시", "주식", "경제"], "scenes": scenes,
            "event_labels": labels, "source_ids": []}


FLAT_RE = re.compile(r"(?<![\d.])[+-]?0\.0+\s*%\s*(?:(?:로|으로)\s*)?(?=보합)")


def tidy_flat(script: dict) -> None:
    """'0.0% 보합' → '보합'. 반올림해서 0.0% 인 움직임은 숫자 없이 보합이라고만 말한다 (대본·자막·음성 공통)."""
    for s in script.get("scenes", []):
        for k in ("narration", "headline"):
            if isinstance(s.get(k), str):
                s[k] = FLAT_RE.sub("", s[k])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mock", action="store_true")
    args = ap.parse_args()
    cfg = load_yaml(ROOT / "config" / "shorts.yaml")
    data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    slot_cfg = cfg["slots"][data["slot"]]

    if args.mock:
        script, usages = mock_script(data), []
    else:
        lo, hi = cfg["script"]["target_chars"]
        system = (ROOT / slot_cfg.get("prompt", "prompts/shorts.md")).read_text(encoding="utf-8") \
            .replace("{{MIN_CHARS}}", str(lo)).replace("{{MAX_CHARS}}", str(hi))
        messages = [{"role": "user", "content": build_user_message(data, slot_cfg)}]
        script, usage, content = call_claude(system, messages, cfg)
        usages = [usage]
        errs = validate(script, data, cfg)
        if errs:
            print("검증 실패 → 다시 쓰기:\n  " + "\n  ".join(errs), file=sys.stderr)
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content": "아래 문제를 모두 고쳐 같은 형식으로 다시 써 주세요. 나머지는 유지하세요.\n- "
                          + "\n- ".join(errs)}]
            script, usage, _ = call_claude(system, messages, cfg)
            usages.append(usage)
    tidy_flat(script)
    # 해시태그: 대본이 고른 것(종목·이유) 앞에, 회차별 기본 태그를 붙인다 (중복 제거, 최대 10개)
    base = slot_cfg.get("hashtags", []) + cfg.get("base_hashtags", [])
    tags = [t.lstrip("#").replace(" ", "") for t in script.get("hashtags", []) + base]
    script["hashtags"] = list(dict.fromkeys(t for t in tags if t))[:10]
    errs = validate(script, data, cfg)
    script["validation_errors"] = errs
    script["usage"] = usages
    script["cost_usd"] = round(sum(cost_of(u) for u in usages), 4)
    script["created_at"] = dt.datetime.now(KST).isoformat()
    Path(args.out).write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"대본 → {args.out}  (장면 {len(script['scenes'])}개, 비용 ${script['cost_usd']:.4f})", file=sys.stderr)
    if errs and not args.mock:
        print("[중단] 다시 써도 검증 실패:\n  " + "\n  ".join(errs), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
