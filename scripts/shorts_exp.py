"""쇼츠 실험: 변형 배정 · 영상별 기록 · 층화 비교와 판정 (규칙은 config/experiments.yaml)."""
from __future__ import annotations

import datetime as dt
import hashlib
from statistics import mean

from common import ROOT, load_yaml
from shorts_calc import rounded


def config() -> dict:
    return load_yaml(ROOT / "config" / "experiments.yaml")


def running(ex: dict) -> dict | None:
    live = [e for e in ex["experiments"] if e["status"] == "running"]
    if len(live) > 1:
        raise ValueError(f"진행 중인 실험은 하나여야 함: {[e['id'] for e in live]}")
    return live[0] if live else None


def assign(exp: dict, slot_name: str, slot: dict, day: dt.date) -> str:
    """같은 회차의 연속 두 편을 한 짝으로 묶고 짝 안에서 순서를 무작위로 → 같은 주 안에서 번갈아 나온다."""
    epoch = dt.date(2026, 11, 30)
    days = slot.get("days", range(7))
    n = sum(1 for i in range((day - epoch).days) if (epoch + dt.timedelta(days=i)).weekday() in days)
    coin = hashlib.sha256(f"{exp['id']}|{slot_name}|{n // 2}".encode()).digest()[0] & 1
    return exp["arms"][(n % 2) ^ coin]


def band(change: float | None, edges: list[float]) -> str:
    if change is None:
        return "-"
    a = abs(change)
    return f"<{edges[0]:g}%" if a < edges[0] else f"{edges[0]:g}~{edges[1]:g}%" if a < edges[1] else f">={edges[1]:g}%"


def record(data: dict, script: dict, render: dict, cfg: dict, target: dt.datetime, ex: dict) -> dict:
    """영상 한 편의 실험 메타데이터."""
    hook = script.get("hook") or {}
    q = next((x for x in data["quotes"] if x["key"] == hook.get("key")), None)
    chg = float(rounded(q)) if q else None
    v = cfg["video"]
    return {"slot": data["slot"], "target": target.isoformat(), "title": script["title"],
            "format": v.get("format_id", ""), "title_template": cfg["script"].get("title_template", ""),
            "first_screen": script["scenes"][0]["visual"] + (f"/{hook['style']}" if q else ""),
            "hero": q["name"] if q else (data.get("topic") or {}).get("term", ""), "hero_change": chg,
            "band": band(chg, ex["bands"]), "seconds": render.get("seconds"),
            "tts_rate": cfg["tts"].get(cfg["tts"]["provider"], {}).get("speaking_rate"),
            "experiment": script.get("experiment", ""), "arm": script.get("arm", "")}


def compare(rows: list[dict], arms: list[str], rules: dict) -> dict:
    """회차×등락 구간 층마다 (둘째 변형 − 첫째 변형) 을 구해 표본 수로 가중 평균한다. 한쪽만 있는 층은 비교에서 뺀다."""
    a, b = arms
    ok = [r for r in rows if r.get("stayed") is not None and r.get("avg_pct") is not None]
    n = {x: sum(1 for r in ok if r["arm"] == x) for x in arms}
    strata: dict = {}
    for r in ok:
        strata.setdefault((r["slot"], r["band"]), {a: [], b: []}).setdefault(r["arm"], []).append(r)
    tot = d_s = d_p = 0.0
    used = {a: 0, b: 0}
    for g in strata.values():
        if g[a] and g[b]:
            w = len(g[a]) * len(g[b]) / (len(g[a]) + len(g[b]))
            d_s += w * (mean(r["stayed"] for r in g[b]) - mean(r["stayed"] for r in g[a]))
            d_p += w * (mean(r["avg_pct"] for r in g[b]) - mean(r["avg_pct"] for r in g[a]))
            tot += w
            used[a] += len(g[a])
            used[b] += len(g[b])
    out = {"n": n, "used": used, "d_stayed": round(d_s / tot, 1) if tot else None, "d_avg_pct": round(d_p / tot, 1) if tot else None}
    least = min(used.values())           # 같은 층끼리 짝이 맞은 편수로 센다
    if least < rules["min_per_arm"]:
        out["verdict"] = f"더 모으기 (비교 가능한 편수 {least}/{rules['min_per_arm']})"
    elif out["d_stayed"] >= rules["adopt_stayed_pp"] and out["d_avg_pct"] >= -rules["max_avgpct_drop_pp"]:
        out["verdict"] = f"채택: {b}"
    elif least < rules["max_per_arm"]:
        out["verdict"] = f"연장 ({least}/{rules['max_per_arm']})"
    else:
        out["verdict"] = f"채택 안 함: {a} 유지"
    return out
