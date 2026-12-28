#!/usr/bin/env python3
"""검색 유입용 글 형식 검사 (제목·첫 요약·소제목·FAQ·댓글 질문)와 에버그린 주제 고르기.

여기 걸리는 것은 '형식' 문제라서, 고칠 기회를 다 쓴 뒤에도 남으면 경고로만 남기고 글은 내보낸다
(사실·출처·중복 문제를 보는 gates.py 는 끝까지 차단).
"""
from __future__ import annotations

import datetime as dt
import re

import gates
from common import ROOT, load_yaml

TITLE_LEN = (18, 32)  # 25자 안팎
BANNED_TAIL = re.compile(r"(확인할\s*것|확인하세요|확인해요|챙기세요|체크|알아보기|살펴보기|총정리)\s*[.!?~]*$")
DATE_RE = re.compile(r"(\d{1,2})월\s*(\d{1,2})일")
DEADLINE_RE = re.compile(r"\d{1,2}월|\d{1,2}일|\d{1,2}/\d{1,2}|까지|마감|기한|부터|연말|월말|이번 ?주|이번 ?달|내년|D-\d")
INTENT_RE = re.compile(r"신청|대상|기한|조건|자격|방법|계산|비교|vs|VS|차이|체크리스트|순서|한도|기준|뜻|고르는|얼마|세금|환급")
AUDIENCE_RE = re.compile(r"청년|직장인|부모|신혼|임신|근로자|자영업|소상공인|프리랜서|은퇴|어르신|65세|세입자|집주인|1인 ?가구|"
                         r"가구|초보|학생|청소년|투자자|가입자|무주택|맞벌이|퇴직")
CHOICE_RE = re.compile(r"어느 ?쪽|어느 ?편|둘 중|중 어디|중 어떤|중에 어|\bvs\b|VS| vs |아니면")
TRADE_CHOICE_RE = re.compile(r"(살까|매수|사는 쪽|담을까).{0,20}(팔까|매도|파는 쪽)|어떤 종목")


def _get(raw: str, key: str) -> str:
    m = re.search(rf"^\[{key}\]\s*\n(.*?)(?=^\[(?:제목|태그|카테고리|본문|출처)\]\s*$|\Z)", raw, re.M | re.S)
    return m.group(1).strip() if m else ""


def _covers(keyword: str, text: str, need: float = 0.6) -> bool:
    """키워드가 (띄어쓰기·조사 차이를 무시하고) 글에 들어 있는지"""
    k, t = gates._norm(keyword), gates._norm(text)
    if k in t:
        return True
    a, b = gates._bigrams(k), gates._bigrams(t)
    return bool(a) and len(a & b) / len(a) >= need


def brief_direction(title: str, moves: dict) -> list[str]:
    """브리핑 제목의 오름·내림이 그 마감일 실제 등락과 맞는지. moves: {'^GSPC': 0.71, ...}"""
    out = []
    if "선물" in title:
        out.append("마감 제목에 '선물' 금지 → 선물은 마감 뒤의 일이라 날짜와 어긋남. 그 마감일에 일어난 일로 쓰기")
    down, up = re.search(r"급락|하락|폭락|밀린|내린", title), re.search(r"급등|상승|반등|오른|뛴", title)
    if bool(down) == bool(up) or not moves:  # 둘 다 있거나(혼조) 없으면 판단하지 않음
        return out
    names = {"반도체": ["^SOX"], "나스닥": ["^IXIC"], "다우": ["^DJI"], "S&P": ["^GSPC"], "SP500": ["^GSPC"]}
    syms = next((v for k, v in names.items() if k in title), ["^GSPC", "^IXIC", "^DJI"])
    vals = [moves[s] for s in syms if moves.get(s) is not None]
    if vals and (all(v > 0 for v in vals) if down else all(v < 0 for v in vals)):
        out.append(f"제목은 '{(down or up).group(0)}'인데 그날 실제 등락은 {', '.join(f'{v:+.2f}%' for v in vals)}")
    return out


def check_title(title: str, tags: list, kind: str, theme: str, basis: str, today: str, recent: list) -> list[str]:
    out = []
    n = len(title)
    if not TITLE_LEN[0] <= n <= TITLE_LEN[1]:
        out.append(f"제목 {n}자 → 25자 안팎({TITLE_LEN[0]}~{TITLE_LEN[1]}자)으로")
    if tags and not _covers(tags[0], title[:len(tags[0]) + 10]):
        out.append(f"제목 앞쪽에 핵심 키워드(첫 태그 '{tags[0]}')가 없음")
    if not (re.search(r"\d", title) or DEADLINE_RE.search(title) or AUDIENCE_RE.search(title)):
        out.append("제목에 숫자·대상·기한 중 하나가 있어야 함")
    if BANNED_TAIL.search(title):
        out.append(f"제목 꼬리말 '{BANNED_TAIL.search(title).group(0)}' 금지 → 구체적인 내용으로 끝내기")
    if kind == "us_brief":
        if theme != "schedule":
            m = DATE_RE.search(title)
            want = dt.date.fromisoformat(basis) if basis else None
            if not m or "마감" not in title:
                out.append("브리핑 제목은 '핵심 이슈 + ○월 ○일 마감' (예: 뉴욕증시 반도체 급락 이유, 12월 28일 마감)")
            elif want and (int(m[1]), int(m[2])) != (want.month, want.day):
                out.append(f"제목 날짜 {m.group(0)} ≠ 실제 마감일 {want.month}월 {want.day}일")
        elif not re.search(r"\d{1,2}/\d{1,2}|\d{1,2}월 ?\d{1,2}일", title):
            out.append("주간 일정 제목에는 날짜 범위(예: 12/28~1/2)가 있어야 함")
        return out
    last = gates._norm(title.split()[-1]) if title.split() else ""
    if last and sum(1 for t in recent if t.split() and gates._norm(t.split()[-1]) == last) >= 2:
        out.append(f"최근 글 제목들이 '{title.split()[-1]}' 로 끝남 → 다른 말로 끝내기")
    if theme == "info_life":
        if not DEADLINE_RE.search(title):
            out.append("저녁 글 제목에는 기한·시행일이 있어야 함 (예: '12월 31일까지', '1월부터')")
    elif not INTENT_RE.search(title):
        out.append("제목에 검색 의도 단어가 있어야 함 (신청 방법·대상·기한·계산법·비교·한도·기준 등)")
    m = re.search(r"(\d{1,2})월\s*(\d{1,2})일\s*까지", title)
    if m and today:
        now = dt.date.fromisoformat(today)
        try:
            end = dt.date(now.year, int(m[1]), int(m[2]))
            if end < now and (now - end).days < 180:
                out.append(f"제목의 기한({m.group(0)})이 이미 지남")
        except ValueError:
            out.append(f"제목 날짜가 잘못됨: {m.group(0)}")
    return out


def check(raw: str, kind: str, theme: str, platform: str, stamp: str, basis: str = "") -> list[str]:
    title, body = _get(raw, "제목").splitlines()[0] if _get(raw, "제목") else "", _get(raw, "본문")
    tags = [t.lstrip("#") for t in _get(raw, "태그").split() if t.startswith("#")]
    recent = [m["title"] for m in gates.recent_metas(platform, stamp, 10) if m["category"] != "오늘의 브리핑"][-10:]
    out = check_title(title, tags, kind, theme, basis, stamp[:10], recent)

    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    text_paras = [p for p in paras if not re.fullmatch(r"\[.+\]", p)]
    # 첫 3줄 요약
    summ = text_paras[0] if text_paras else ""
    if not summ.startswith(">"):
        out.append("본문 맨 앞에 '> ' 요약 상자가 없음")
    elif tags and not _covers(tags[0], summ):
        out.append(f"첫 요약 줄에 핵심 키워드 '{tags[0]}' 가 없음")
    # 소제목
    heads = [re.sub(r"^(▶|#{2,3})\s*", "", p.splitlines()[0]) for p in text_paras if re.match(r"▶|#{2,3} ", p)]
    if tags:
        hit = [h for h in heads if any(_covers(t, h) for t in tags)]
        if len(hit) < 2:
            out.append(f"소제목 중 키워드(태그 말)나 변형이 들어간 것이 {len(hit)}개 → 2개 이상")
    # FAQ
    parts = re.split(r"^(?:▶|##)\s*자주 묻는 질문.*$", body, maxsplit=1, flags=re.M)
    qs, ans = (re.findall(r"^Q\d?[.:] ?.+", parts[-1], re.M), re.findall(r"^A\d?[.:] ?.+", parts[-1], re.M)) if len(parts) > 1 else ([], [])
    if not 2 <= len(qs) <= 3 or len(ans) != len(qs):
        out.append(f"글 끝 '자주 묻는 질문'에 'Q. …' 다음 줄 'A. …' 형식으로 2~3개 필요 (현재 질문 {len(qs)}개·답 {len(ans)}개)")
    # 네이버: 고르는 댓글 질문
    if platform == "naver":
        tail = " ".join(text_paras[-2:])
        if "?" not in tail or not CHOICE_RE.search(tail):
            out.append("마지막 댓글 질문을 고르는 형식으로 (예: '청약통장, 깨는 쪽 vs 담보대출 쪽 어느 쪽이세요?')")
        if TRADE_CHOICE_RE.search(tail):
            out.append("댓글 질문이 매수·매도를 고르게 하면 안 됨 → 생활·습관·선택 기준을 묻기")
    # 키워드 도배
    if tags and len(gates._norm(tags[0])) >= 3:
        k = gates._norm(tags[0])
        cnt, size = gates._norm(body).count(k), len(gates._norm(body))
        if cnt > 8 and cnt * len(k) / max(size, 1) > 0.04:
            out.append(f"키워드 '{tags[0]}' 를 {cnt}번 반복 → 절반으로 줄이기 (키워드 도배)")
    return out


# ── 에버그린 주제 ────────────────────────────────────────
def evergreen_topics(stamp: str, n: int = 5, days: int = 90) -> list[dict]:
    """최근 days 일에 쓰지 않은 주제를 목록 순서대로 n개. 계절이 지정된 주제는 그 달에만."""
    month = int(stamp[5:7])
    metas = [m for p in ("naver", "tistory") for m in gates.recent_metas(p, stamp, days)]
    used = " ".join(gates._norm(m["title"]) + " " + " ".join(m["tags"]) for m in metas)
    out = [t for t in load_yaml(ROOT / "config" / "evergreen.yaml")["topics"]
           if (not t.get("months") or month in t["months"]) and not any(gates._norm(k) in used for k in t["match"])]
    out.sort(key=lambda t: 0 if t.get("months") else 1)  # 제철 주제 먼저
    return out[:n]


def pillars_due(today: dt.date) -> list[dict]:
    """분기 갱신 때가 된 기둥 글"""
    out = []
    for p in load_yaml(ROOT / "config" / "pillars.yaml")["pillars"]:
        d = p["updated"] if isinstance(p["updated"], dt.date) else dt.date.fromisoformat(str(p["updated"]))
        if (today - d).days >= p.get("every_days", 90):
            out.append(p)
    return out
