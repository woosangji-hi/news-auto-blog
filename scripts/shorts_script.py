#!/usr/bin/env python3
"""쇼츠 대본 작성: 수집 데이터(data.json) → Claude API(구조화 출력) → script.json

  python scripts/shorts_script.py --data data/shorts/<stamp>/data.json --out data/shorts/<stamp>/script.json
  python scripts/shorts_script.py --data ... --out ... --mock     # API 호출 없이 테스트용 대본

블로그는 Claude Code(에이전트)로 쓰지만, 쇼츠 대본은 짧고 재료가 정해져 있어 Messages API 한 번 호출이면 충분하다.
→ 회차당 비용이 블로그보다 훨씬 작다 (쇼츠가이드.md 의 비용 표 참고).
검증(숫자·금지어·구성)에 걸리면 오류를 알려 주고 최대 두 번 다시 쓰게 한다.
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
import shorts_extras as extras  # noqa: E402
from common import KST, ROOT, load_yaml  # noqa: E402
from shorts_calc import diff_pp, ratio, rounded, signed_pct  # noqa: E402

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

# hero 첫 화면 / compare 두 대상 같은 눈금 비교 / bars 0 기준 막대 / news 보도 카드 / schedule 주간 일정 / answer 마지막 답
# 설명편: ask 첫 질문 / concept 설명 카드 / takeaway 마지막 한 줄 정리
VISUALS = ["hero", "compare", "bars", "news", "schedule", "answer", "ask", "concept", "takeaway"]


def _obj(**props) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


STR, INT = {"type": "string"}, {"type": "integer"}
SCHEMA = _obj(
    title=STR,
    hook=_obj(style={"type": "string", "enum": ["change", "ratio", "none"]}, key=STR, base_key=STR),
    cover_text=STR,
    description=STR,
    hashtags={"type": "array", "items": STR},
    scenes={"type": "array", "items": _obj(
        narration=STR, visual={"type": "string", "enum": VISUALS}, keys={"type": "array", "items": STR},
        headline=STR, sub1=STR, sub2=STR,
        points={"type": "array", "items": _obj(text=STR, source_id=INT)})},   # news 장면의 보도 내용
    event_labels={"type": "array", "items": _obj(key=STR, label=STR, meaning=STR)},   # schedule 화면의 일정 이름·볼 내용
    source_ids={"type": "array", "items": INT},
)
WEEKDAY = "월화수목금토일"


def say_pct(q: dict) -> str:
    """말할 등락률: 소수 첫째 자리로 사사오입, 부호 없이 (방향은 상승/하락으로 말한다). 예: -1.15% → "1.2%" """
    return f"{abs(rounded(q))}%"


def comparable(data: dict) -> list[dict]:
    """등락률끼리 비교할 수 있는 종목·지수 (금리·환율·유가 제외)."""
    return [q for q in data["quotes"] if q["group"] != "macro"]


def say_dir(q: dict) -> str:
    return "보합" if say_pct(q) == "0.0%" else ("상승" if q["change_pct"] > 0 else "하락")


def build_explain_message(data: dict) -> str:
    t = data["topic"]
    return "\n".join([f"주제: {t['term']}", f"첫 질문 예시: {t['question']}", "",
                      "[사실] (이 내용만 사용. 숫자도 여기 있는 것만)"] + [f"- {f}" for f in t["facts"]]
                     + ["", f"추천 해시태그: {', '.join(t.get('tags', []))}"])


def topic_numbers(t: dict) -> set[str]:
    ok = {str(i) for i in range(0, 13)}
    for f in [t["term"], t["question"], *t["facts"]]:
        for n in NUM_RE.findall(f):
            ok |= _num_variants(float(n.replace(",", "")))
    return ok


def validate_explain(script: dict, data: dict, cfg: dict) -> list[str]:
    errs, t, scenes = [], data["topic"], script["scenes"]
    narr = " ".join(s["narration"] for s in scenes)
    n = len(re.sub(r"\s", "", narr))
    lo, hi = cfg["slots"][data["slot"]].get("target_chars", cfg["script"]["target_chars"])
    if not lo * 0.85 <= n <= hi * 1.15:
        errs.append(f"{SOFT}나레이션 분량 {n}자 (목표 {lo}~{hi}자)")
    if n > hi * 1.6:
        errs.append(f"나레이션이 너무 김: {n}자")
    if not 4 <= len(scenes) <= 6:
        errs.append(f"장면 수 {len(scenes)}개 (5개)")
    if scenes and (scenes[0]["visual"] != "ask" or scenes[-1]["visual"] != "takeaway"):
        errs.append("첫 장면은 ask, 마지막 장면은 takeaway")
    for i, s in enumerate(scenes, 1):
        if 1 < i < len(scenes) and s["visual"] != "concept":
            errs.append(f"장면{i}: 가운데 장면은 concept")
        if s["visual"] in ("concept", "takeaway") and not 1 <= len(s["points"]) <= 3:
            errs.append(f"장면{i}: points 1~3개")
        for p in s["points"]:
            if len(p["text"]) > 30:
                errs.append(f"{SOFT}장면{i}: 카드 문장 {len(p['text'])}자 → 30자 이내")
        for name, limit in (("headline", 24), ("sub1", 22), ("sub2", 26)):
            if len(s[name]) > limit:
                errs.append(f"{SOFT}장면{i}: {name} {len(s[name])}자 → {limit}자 이내로")
        if not s["headline"].strip():
            errs.append(f"장면{i}: headline 이 비어 있음")
    term = re.sub(r"[\"'·]", "", t["term"]).split()[0]
    if term not in script["title"][:20]:
        errs.append(f"제목 앞부분에 용어 '{t['term']}' 이(가) 나와야 함")
    ok = topic_numbers(t)
    texts = [script["title"], script["description"], script["cover_text"]] + [x for s in scenes for x in scene_texts(s)]
    for x in texts:
        for m in NUM_RE.findall(x or ""):
            raw = m.replace(",", "")
            if (raw.rstrip("0").rstrip(".") if "." in raw else raw) not in ok:
                errs.append(f"[사실]에 없는 숫자 '{m}' — \"{x[:40]}\"")
    for p in cfg.get("banned_phrases", []):
        if any(p in (x or "") for x in texts):
            errs.append(f"금지 표현: '{p}'")
    return list(dict.fromkeys(errs))


def build_user_message(data: dict, slot_cfg: dict) -> str:
    if data.get("topic"):
        return build_explain_message(data)
    now = dt.datetime.fromisoformat(data["fetched_at"])
    lines = [f"회차: {data['title']} — {now:%Y년 %m월 %d일}({WEEKDAY[now.weekday()]}) {now:%H:%M} 기준 (한국 시간)",
             f"이 영상은 {slot_cfg['post_at']}에 올라갑니다.", "",
             "[시세] (출처: Yahoo Finance. 이 숫자만 사용)",
             f"key | 이름 | 구분 | 현재/종가 | {data.get('change_basis', '전일 대비')} | 말할 등락률(반올림 완료) | 기준일 | 세션"]
    for q in data["quotes"]:
        chg = f"{q['change']:+,.0f}" if abs(q["last"]) >= 1000 else f"{q['change']:+,.2f}"
        lines.append(f"{q['key']} | {q['name']} | {q['group']} | {q['last_text']}{q['unit'] if q['unit'] != '%' else ''} | "
                     f"{q['change_text']} ({chg}) | "
                     f"{'금리라 %포인트로' if q['unit'] == '%' else say_pct(q) + ' ' + say_dir(q)} | {q['date']} | {q['session']}")
    if series := slot_cfg.get("series"):
        moved = sorted((q for q in data["quotes"] if q["name"] in series), key=lambda x: -abs(x["change_pct"]))
        lines += ["", f"[종목 시리즈] 첫 화면 주인공(hook.key)은 이 종목 중에서 고릅니다: {', '.join(series)}",
                  f"  (오늘 가장 크게 움직인 순서: {', '.join(q['name'] + ' ' + signed_pct(q) for q in moved)})",
                  "  예외: 지수가 3% 이상 움직였고 시리즈 종목 누구보다 크게 움직였으면 그 지수를 주인공으로 해도 됩니다."]
    if not data.get("events"):
        qs = sorted(comparable(data), key=lambda x: -abs(x["change_pct"]))
        lines += ["", "[비교 계산값] (차이·배수는 이 표의 값만 사용. 배수가 없는 짝은 배수로 말하지 않기)"]
        for i, a in enumerate(qs):
            for b in qs[i + 1:]:
                r = ratio(a, b)
                times = f" · {a['name']}이(가) {b['name']}의 {'' if r[1] else '약 '}{r[0]}배" if r else ""
                lines.append(f"{a['name']} {signed_pct(a)} / {b['name']} {signed_pct(b)}: 차이 {diff_pp(a, b)}%p{times}")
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
        ok |= _num_variants(float(rounded(q)))   # 화면·음성과 같은 사사오입 값 (-1.15 → 1.2, 파이썬 기본 반올림은 1.1)
        if q["unit"] == "%":  # 금리 변화: bp 와 %포인트
            ok |= _num_variants(q["change"] * 100) | _num_variants(q["change"])
    qs = comparable(data)
    for a in qs:                          # 두 등락률의 차이(%p)와 배수
        for b in qs:
            if a is not b:
                ok.add(diff_pp(a, b))
                r = ratio(a, b)
                if r:
                    ok.add(r[0])
    for e in data.get("events", []):  # 일정의 날짜·시각·예상치·이전치
        ok |= {str(i) for i in range(0, 25)}
        for f in (e["kst_text"], e["name"], e.get("forecast", ""), e.get("previous", "")):
            for n in NUM_RE.findall(f or ""):
                ok |= _num_variants(float(n.replace(",", "")))
    for h in data["headlines"]:
        for n in NUM_RE.findall(h["title"]):
            ok |= _num_variants(float(n.replace(",", "")))
    now = dt.datetime.fromisoformat(data["fetched_at"])
    ok |= {str(now.hour), str(now.minute)}   # "21시 45분 기준"
    for d in range(-7, 8):
        day = now + dt.timedelta(days=d)
        ok |= {str(day.month), str(day.day), str(day.year)}
    return ok


SOFT = "[형식] "   # 이 표시가 붙은 오류는 다시 써도 남으면 그냥 진행한다 (화면이 글자 크기를 알아서 줄임)


def scene_texts(s: dict) -> list[str]:
    """검사할 글 묶음: 읽는 말, 제목, 자막(두 줄을 이어서), 보도 카드."""
    return [x for x in [s["narration"], s["headline"], f"{s['sub1']} {s['sub2']}".strip()]
            + [p["text"] for p in s.get("points", [])] if x]


def check_quote_text(t: str, quotes: list[dict]) -> list[str]:
    """종목 이름 뒤에 나오는 등락률·부호·방향이 [시세]와 같은지. 다음 종목 이름이 나오기 전까지만 본다."""
    errs, spots = [], []
    for q in sorted(quotes, key=lambda x: -len(x["name"])):      # '나스닥 선물' 을 '나스닥' 보다 먼저
        # 'SK하이닉스' 는 '하이닉스' 로 줄여 말하기도 한다
        for m in re.finditer(re.escape(q["name"]) + ("|하이닉스" if q["name"] == "SK하이닉스" else ""), t):
            if "선물" not in q["name"] and t[m.end():].lstrip().startswith("선물"):
                continue             # 정규장 회차에서 '나스닥 선물' 을 나스닥 지수로 착각하지 않게
            if not any(a <= m.start() < b for a, b, _ in spots):
                spots.append((m.start(), m.end(), q))
    spots.sort(key=lambda x: x[0])
    for i, (_, e, q) in enumerate(spots):
        if q["unit"] == "%":
            continue
        seg = t[e: spots[i + 1][0] if i + 1 < len(spots) else len(t)]
        m = re.search(r"([+\-−]?)\s*(\d+(?:\.\d+)?)\s*%(?!\s*(?:포인트|p))", seg)
        v = rounded(q)
        if m:
            if f"{float(m.group(2)):.1f}" != f"{abs(v)}":
                errs.append(f"{q['name']} 등락률은 '{say_pct(q)}'로 써야 함 (지금: '{m.group(2)}%' — \"{t[:40]}\")")
            if m.group(1) and v and (m.group(1) == "+") != (v > 0):
                errs.append(f"{q['name']} 부호가 반대 ('{m.group(0)}', 실제 {signed_pct(q)})")
        near = "" if re.search(r"까|\?", seg[:40]) else seg[:30]      # "~도 올랐을까요?" 는 질문이라 방향 검사에서 뺌
        rose, fell = re.search(r"올랐|상승|급등|뛰었|뛴", near), re.search(r"내렸|하락|떨어|급락|밀렸|빠졌", near)
        if v < 0 and rose and not fell:
            errs.append(f"{q['name']}은(는) 하락({signed_pct(q)})인데 상승으로 표현했을 수 있음 — \"{t[:40]}\"")
        if v > 0 and fell and not rose:
            errs.append(f"{q['name']}은(는) 상승({signed_pct(q)})인데 하락으로 표현했을 수 있음 — \"{t[:40]}\"")
    return errs


def check_derived(t: str, around: list[dict], head_nums: set[str]) -> list[str]:
    """'2.6%p', '4배' 가 실제로 함께 말한 종목들의 차이·배수인지."""
    errs = []
    diffs = {diff_pp(a, b) for a in around for b in around if a is not b}
    times = {r[0] for a in around for b in around if a is not b and (r := ratio(a, b))}
    norm = lambda x: f"{float(x):g}"  # noqa: E731
    for n in re.findall(r"(\d+(?:\.\d+)?)\s*%\s*(?:p|포인트)", t):
        if norm(n) not in {norm(x) for x in diffs} | head_nums:
            errs.append(f"차이 '{n}%p'가 [비교 계산값]과 다름 — \"{t[:40]}\"")
    for n in re.findall(r"(\d+(?:\.\d+)?)\s*배(?![가-힣]*당)", t):
        if norm(n) not in {norm(x) for x in times} | head_nums:
            errs.append(f"'{n}배'가 [비교 계산값]과 다름 — \"{t[:40]}\"")
    return errs


def validate(script: dict, data: dict, cfg: dict) -> list[str]:
    if data.get("topic"):
        return validate_explain(script, data, cfg)
    errs = []
    scenes, weekly = script["scenes"], bool(data.get("events"))
    qmap = {q["key"]: q for q in data["quotes"]}
    cmp_keys = {q["key"] for q in comparable(data)}
    ekeys = {e["key"] for e in data.get("events", [])}
    labels = {x["key"] for x in script.get("event_labels", []) if x.get("label")}
    narr = " ".join(s["narration"] for s in scenes)
    n = len(re.sub(r"\s", "", narr))
    lo, hi = cfg["slots"][data["slot"]].get("target_chars", cfg["script"]["target_chars"])
    if not lo * 0.85 <= n <= hi * 1.15:
        errs.append(f"{SOFT}나레이션 분량 {n}자 (목표 {lo}~{hi}자)")
    if n > hi * 1.6:
        errs.append(f"나레이션이 너무 김: {n}자 (목표 {lo}~{hi}자)")
    if not 3 <= len(scenes) <= 6:
        errs.append(f"장면 수 {len(scenes)}개 (5개)")
    if scenes and not weekly and (scenes[0]["visual"] != "hero" or scenes[-1]["visual"] != "answer"):
        errs.append("첫 장면은 hero, 마지막 장면은 answer 여야 함")
    for i, s in enumerate(scenes, 1):
        v, keys = s["visual"], s["keys"]
        if v == "schedule":
            if bad := [k for k in keys if k not in ekeys]:
                errs.append(f"장면{i}: 없는 일정 key {bad} (schedule 장면은 E키만)")
            if nolabel := [k for k in keys if k in ekeys and k not in labels]:
                errs.append(f"장면{i}: event_labels 에 이름이 없는 일정 {nolabel}")
            if not 1 <= len(keys) <= 2:
                errs.append(f"장면{i}: 일정은 한 화면에 1~2개")
        elif v in ("compare", "bars", "answer"):
            if bad := [k for k in keys if k not in cmp_keys]:
                errs.append(f"장면{i}: 쓸 수 없는 시세 key {bad} (지수·종목만, 금리·환율·유가 제외)")
            want = {"compare": (2, 2), "bars": (2, 4), "answer": (1, 2)}[v]
            if not want[0] <= len(keys) <= want[1] or len(set(keys)) != len(keys):
                errs.append(f"장면{i}: {v} 장면의 keys 는 서로 다른 {want[0]}~{want[1]}개")
        elif v == "news":
            if not 1 <= len(s["points"]) <= 2:
                errs.append(f"장면{i}: news 장면은 points 1~2개")
            if any(not 1 <= p["source_id"] <= len(data["headlines"]) for p in s["points"]):
                errs.append(f"장면{i}: points 의 source_id 는 헤드라인 번호여야 함")
        if v != "hero" and not s["headline"].strip():
            errs.append(f"장면{i}: headline 이 비어 있음")
        for name, limit in (("headline", 22), ("sub1", 22), ("sub2", 26)):
            if len(s[name]) > limit:
                errs.append(f"{SOFT}장면{i}: {name} {len(s[name])}자 → {limit}자 이내로")
        if not s["sub1"].strip():
            errs.append(f"{SOFT}장면{i}: sub1 자막이 비어 있음")
    # 첫 화면 주인공: 제목·첫 문장·큰 숫자가 같은 종목이어야 한다
    hk = script["hook"]
    hooked = [qmap[k] for k in (hk["key"], hk["base_key"]) if k in qmap]
    if not weekly:
        q = qmap.get(hk["key"])
        if hk["style"] == "none" or hk["key"] not in cmp_keys:
            errs.append("hook.key 는 [시세]의 지수·종목 key 여야 함")
        else:
            if hk["style"] == "ratio" and (hk["base_key"] not in cmp_keys or not ratio(q, qmap[hk["base_key"]])):
                errs.append("hook.style=ratio 는 [비교 계산값]에 배수가 있는 짝만 가능 (아니면 change 로)")
            if scenes and q["name"] not in scenes[0]["narration"]:
                errs.append(f"첫 문장에 주인공 '{q['name']}' 이(가) 나와야 함")
            if q["name"] not in script["title"][:24]:
                errs.append(f"제목 앞부분에 주인공 '{q['name']}' 이(가) 나와야 함")
            series = cfg["slots"][data["slot"]].get("series", [])
            if series and q["name"] not in series:
                top = max((abs(rounded(x)) for x in data["quotes"] if x["name"] in series), default=0)
                if not (q["group"] == "index" and abs(rounded(q)) >= 3 and abs(rounded(q)) > top):
                    errs.append(f"주인공은 [종목 시리즈]({', '.join(series)}) 중에서 골라야 함 (지금: {q['name']})")
            if series and q["name"] in series and not script["title"].startswith(f"{q['name']} 주가"):
                errs.append(f"제목은 '{q['name']} 주가' 로 시작해야 함 (검색용) — 예: \"{q['name']} 주가 {signed_pct(q)}, …\"")
            if scenes and scenes[-1]["visual"] == "answer" and hk["style"] == "change" and len(scenes[-1]["keys"]) == 2 \
                    and hk["key"] not in scenes[-1]["keys"]:
                errs.append(f"{SOFT}마지막 장면 keys 에 첫 장면 주인공({hk['key']})을 넣어 질문에 답하기")
        # 질문에서 꺼낸 비교 대상이 첫 화면 문구와 마지막 답에서 같은지
        asked = scenes[0]["narration"] + " " + scenes[0]["sub1"] + " " + scenes[0]["sub2"] if scenes else ""
        rivals = [x for x in comparable(data) if x["key"] not in (hk["key"], hk["base_key"])
                  and (x["name"] in asked or x["name"] in script["cover_text"])]
        if len(rivals) > 1 and script["cover_text"]:
            errs.append(f"{SOFT}첫 장면의 말·자막·cover_text 가 서로 다른 대상을 묻고 있음 ({', '.join(x['name'] for x in rivals)}) → 하나로")
        if len(rivals) == 1 and len(scenes[-1]["keys"]) == 2 and rivals[0]["key"] not in scenes[-1]["keys"]:
            errs.append(f"{SOFT}첫 질문은 '{rivals[0]['name']}'과(와)의 비교인데 마지막 장면이 다른 대상으로 답함")
    if re.match(r"\s*\[?\d{1,2}/\d{1,2}", script["title"]):
        errs.append("제목을 날짜로 시작하지 말 것 (날짜는 맨 끝 ' | 회차 날짜' 에)")
    labels_text = [f"{x['label']} {x['meaning']}" for x in script.get("event_labels", [])]
    loose = [x for x in (script["title"], script["cover_text"], script["description"], *labels_text) if x]
    for p in cfg.get("banned_phrases", []):
        if any(p in x for x in loose) or any(p in x for s in scenes for x in scene_texts(s)):
            errs.append(f"금지 표현: '{p}'")
    ok = allowed_numbers(data)
    head_nums = {f"{float(x.replace(',', '')):g}" for h in data["headlines"] for x in NUM_RE.findall(h["title"])}
    for e in data.get("events", []):
        head_nums |= {f"{float(x.replace(',', '')):g}" for f in (e.get("forecast"), e.get("previous")) for x in NUM_RE.findall(f or "")}
    allq = comparable(data)
    groups = [(x, [q for q in allq if q["name"] in x or q in hooked]) for x in loose]
    for s in scenes:
        joined = " ".join(scene_texts(s))
        near = [q for q in allq if q["name"] in joined or q["key"] in s["keys"] or q in hooked]
        groups += [(x, near) for x in scene_texts(s)]
    for text, near in groups:
        for m in NUM_RE.findall(text):
            raw = m.replace(",", "")
            norm = raw.rstrip("0").rstrip(".") if "." in raw else raw
            if norm not in ok:
                errs.append(f"근거 없는 숫자 '{m}' — \"{text[:40]}\"")
        if re.search(r"\d\s*%\s*대", text):
            errs.append(f"'~%대' 대신 소수 첫째 자리까지 — \"{text[:40]}\"")
        if re.search(r"배\s*(?:나|로|가량|정도)?\s*(?:더\s*)?(?:올|상승|뛰|뛴|급등|내렸|내린|하락|급락)", text):
            errs.append(f"'N배 올랐다'는 주가가 N배 됐다는 뜻이 됨 → 'A의 상승률은 B의 N배' 로 — \"{text[:40]}\"")
        errs += check_quote_text(text, data["quotes"])
        errs += check_derived(text, near, head_nums)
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
    """API 없이 화면을 시험하기 위한 대본."""
    def sc(narration, visual, keys, headline, sub1, sub2="", points=()):
        return {"narration": narration, "visual": visual, "keys": keys, "headline": headline,
                "sub1": sub1, "sub2": sub2, "points": list(points)}

    word = lambda x: "올랐습니다" if rounded(x) > 0 else "내렸습니다" if rounded(x) < 0 else "보합입니다"  # noqa: E731
    say = lambda x: f"{x['name']}, {say_pct(x)} {word(x)}." if rounded(x) else f"{x['name']}, {word(x)}."  # noqa: E731
    out = {"cover_text": "", "description": "테스트용 대본입니다.", "hashtags": ["증시"], "event_labels": [], "source_ids": []}
    if t := data.get("topic"):
        f = t["facts"]
        pts = lambda *xs: [{"text": x[:30], "source_id": 0} for x in xs]  # noqa: E731
        scenes = [sc(f"{t['question']}", "ask", [], t["question"], "테스트 대본입니다.", "오늘의 용어를 풀어 봅니다."),
                  sc("첫 번째 설명입니다.", "concept", [], "무엇일까?", "첫 번째 설명", "", pts(f[0], f[1])),
                  sc("두 번째 설명입니다.", "concept", [], "어떻게 될까?", "두 번째 설명", "", pts(f[2])),
                  sc("세 번째 설명입니다.", "concept", [], "알아 둘 점", "세 번째 설명", "", pts(f[3], f[-1])),
                  sc("정리입니다.", "takeaway", [], "한 줄 정리", "정리합니다.", "", pts(f[-1]))]
        return {"title": f"[테스트] {t['term']} | 1분 증시 용어", "hook": {"style": "none", "key": "", "base_key": ""},
                "scenes": scenes, **out}
    ev = data.get("events", [])
    if ev:
        pick = ev[:4]
        out["event_labels"] = [{"key": e["key"], "label": e["name"][:14], "meaning": "테스트 설명"} for e in pick]
        pairs = [pick[:2], pick[2:4]]
        scenes = [sc("테스트 대본입니다. 이번 주 일정입니다.", "schedule", [e["key"] for e in p], "이번 주, 주요 일정 두 가지",
                     "테스트 대본입니다.", "이름은 원문 그대로 보여 줍니다.") for p in pairs if p]
        scenes.append(scenes[0])
        return {"title": "[테스트] 이번 주 증시 일정", "hook": {"style": "none", "key": "", "base_key": ""}, "scenes": scenes, **out}
    qs = sorted(comparable(data), key=lambda x: -abs(x["change_pct"]))
    a, b = qs[0], qs[1]
    base = next((x for x in qs[1:] if ratio(a, x)), None)
    scenes = [
        sc(f"{say(a)} 다른 종목은 어땠을까요?", "hero", [], "", "테스트 대본입니다.", "다른 종목은 어땠을까요?"),
        sc(f"{say(a)} {say(b)}", "compare", [a["key"], b["key"]], "얼마나 차이 났을까?", "같은 눈금으로 비교합니다."),
        sc("종목별 등락률입니다.", "bars", [x["key"] for x in qs[:4]], "종목마다 엇갈린 하루", "종목별 등락률입니다."),
        sc("보도 화면 시험입니다.", "news", [], "어떤 소식이 있었나", "보도 화면 시험입니다.", "",
           [{"text": h["title"][:24], "source_id": i} for i, h in enumerate(data["headlines"][:2], 1)]),
        sc(f"두 등락률은 {diff_pp(a, b)}%p 차이 났습니다.", "answer", [a["key"], b["key"]], "질문의 답은 이 숫자",
           "두 등락률의 차이입니다."),
    ]
    return {"title": f"[테스트] {a['name']} {signed_pct(a)} | {data['title']}",
            "hook": {"style": "ratio" if base else "change", "key": a["key"], "base_key": base["key"] if base else ""},
            "scenes": scenes, **out, "cover_text": f"{b['name']}는?"}


FLAT_RE = re.compile(r"(?<![\d.])[+-]?0\.0+\s*%\s*(?:(?:로|으로)\s*)?(?=보합)")


def tidy_flat(script: dict) -> None:
    """'0.0% 보합' → '보합'. 반올림해서 0.0% 인 움직임은 숫자 없이 보합이라고만 말한다 (대본·자막·음성 공통)."""
    for s in script.get("scenes", []):
        for k in ("narration", "headline", "sub1", "sub2"):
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
        lo, hi = slot_cfg.get("target_chars", cfg["script"]["target_chars"])
        system = (ROOT / slot_cfg.get("prompt", "prompts/shorts.md")).read_text(encoding="utf-8") \
            .replace("{{MIN_CHARS}}", str(lo)).replace("{{MAX_CHARS}}", str(hi))
        messages = [{"role": "user", "content": build_user_message(data, slot_cfg)}]
        usages = []
        for attempt in range(3):     # 처음 1번 + 고쳐 쓰기 최대 2번
            script, usage, content = call_claude(system, messages, cfg)
            usages.append(usage)
            tidy_flat(script)
            errs = validate(script, data, cfg)
            if not errs or attempt == 2 or (attempt and all(e.startswith(SOFT) for e in errs)):
                break
            print("검증 실패 → 다시 쓰기:\n  " + "\n  ".join(errs), file=sys.stderr)
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content": "아래 문제를 모두 고쳐 같은 형식으로 다시 써 주세요. 나머지는 유지하세요.\n- "
                          + "\n- ".join(errs)}]
    tidy_flat(script)
    # 해시태그: 대본이 고른 것(종목·이유) 앞에, 회차별 기본 태그를 붙인다 (중복 제거, 최대 10개)
    raw_tags = list(script.get("hashtags", []))
    base = slot_cfg.get("hashtags", []) + cfg.get("base_hashtags", [])
    hero = next((q for q in data["quotes"] if q["key"] == (script.get("hook") or {}).get("key")), None)
    if hero and hero["name"] in slot_cfg.get("series", []):     # 종목 시리즈: '엔비디아', '엔비디아주가' 태그를 맨 앞에
        base = [hero["name"], f"{hero['name']}주가"] + base
    tags = [t.lstrip("#").replace(" ", "") for t in (base[:2] if hero and hero["name"] in slot_cfg.get("series", []) else [])
            + script.get("hashtags", []) + base]
    script["hashtags"] = list(dict.fromkeys(t for t in tags if t))[:10]
    errs = validate(script, data, cfg)
    script["validation_errors"] = errs
    # 검사를 통과한 대본에 공통 요소를 붙인다: 설명란 첫 줄, 태그, 해시태그 3~5개, 엔딩 장면
    now = dt.datetime.fromisoformat(data["fetched_at"])
    script["slot"] = data["slot"]
    script["seo_line"], script["tags"] = extras.search_text(data, {**script, "hashtags": raw_tags}, cfg)
    script["hashtags"] = extras.hashtags(data, {**script, "hashtags": raw_tags}, cfg)
    script["scenes"].append(extras.ending(cfg, data["slot"], now))
    script["usage"] = usages
    script["cost_usd"] = round(sum(cost_of(u) for u in usages), 4)
    script["created_at"] = dt.datetime.now(KST).isoformat()
    Path(args.out).write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"대본 → {args.out}  (장면 {len(script['scenes'])}개, 비용 ${script['cost_usd']:.4f})", file=sys.stderr)
    if errs:
        print("남은 지적:\n  " + "\n  ".join(errs), file=sys.stderr)
    if any(not e.startswith(SOFT) for e in errs) and not args.mock:
        print("[중단] 다시 써도 검증 실패", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
