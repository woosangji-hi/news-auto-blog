#!/usr/bin/env python3
"""발행 전 품질 게이트. validate.py 와 pipeline.py 가 함께 쓴다.

  1) unfinished_phrases  "확인하지 못했어요" 같은 미완성·작업 일지 문구
  2) check_numbers       본문 핵심 수치 ↔ 출처 대조, 수치 범위(전체 규모인지 개별 상품인지)
  3) check_duplicate     최근 7일 글과 제목·핵심 키워드 겹침 / 증시 마감일 재탕
  4) normalize_tags      #S&P500 → #SP500 처럼 깨지는 태그 고치기
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from common import ROOT, norm_url

DRAFTS = ROOT / "drafts"
BASIS_FILE = ROOT / "data" / "brief_basis.json"

# ── 1) 미완성 문구 ───────────────────────────────────────
# 뉴스 내용("위협이 확인되지 않은 상태")은 통과시키고, 글쓴이가 조사를 못 끝냈다는 말만 잡는다.
_SELF = r"(?:기사|보도|요약|자료|공고문?|이 글|이번 글|오늘 자료|공식 페이지|원문|제가)"
UNFINISHED = [re.compile(p) for p in (
    r"확인(?:하지|을|을 하지)\s*(?:못|않았)",
    r"확인이\s*(?:안\s*[돼된되됐]|되지\s*않|어려)",
    r"원문(?:을|이|에서|으로)?\s*(?:열|확인)",
    r"(?:표에|표에는|표에서|따로|일부러|여기서는|이 글에서는?|본문에)[^.\n]{0,25}"
    r"(?:넣지|적지|쓰지|담지|싣지|포함하지|기재하지|제외)\s*(?:못|않|했)",
    r"(?:넣지|담지|싣지)\s*못",
    r"(?:못해|못했으므로|않아|않아서|없어)\s*(?:적지|기재하지|쓰지)\s*않",
    r"같은\s*(?:상품|제도|내용)인지(?:는|도)?\s*(?:확인|모르|알)",
    _SELF + r"[^.\n]{0,45}(?:나오지|나와 있지|확인되지|나타나지|담기지)\s*않",
    r"이번\s*(?:회차|조사|확인 범위|수집)",
    r"수집(?:한|된)?\s*(?:자료|데이터|목록)",
    r"시세\s*(?:자료|파일)에",
    r"(?:이번|오늘)\s*자료(?:로는|에서는?)[^.\n]{0,25}(?:없|않|못)",
    r"##?\s*확인되지 않은",
)]


def unfinished_phrases(text: str) -> list[str]:
    """걸린 문장 목록 (같은 문장은 한 번만)"""
    out = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        if any(p.search(sent) for p in UNFINISHED) and sent.strip() not in out:
            out.append(sent.strip())
    return out


# ── 2) 수치 ↔ 출처 ───────────────────────────────────────
_UNIT = r"(?:원|달러|명|가구|세대|건|배|퍼센트포인트|%\s*포인트|%p|퍼센트|%)"
_NUM = (r"\d[\d,]*(?:\.\d+)?\s*(?:조|억|만|천|백)?"
        r"(?:\s*\d[\d,]*(?:\.\d+)?\s*(?:조|억|만|천|백))*(?:\s*\d[\d,]*)?")
KEY_NUM_RE = re.compile(rf"({_NUM})\s*({_UNIT})")
_PART_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(조|억|만|천|백)?")
_BIG = {"조": 10**12, "억": 10**8, "만": 10**4}
_SMALL = {"천": 1000, "백": 100}
SCOPES = ("전체 규모", "개별 상품·기관", "1인·1건 기준", "비율·지표", "일정·기준", "계산 예시")
_HEDGE = re.compile(r"약|안팎|가까이|육박|정도|넘|이상|수준|남짓|원대|%대|쯤|여\s")


def parse_number(s: str) -> float:
    """'5천900억' → 590000000000, '1만364' → 10364, '3,071.5' → 3071.5"""
    total = section = 0.0
    for num, unit in _PART_RE.findall(s):
        v = float(num.replace(",", ""))
        if unit in _SMALL:
            section += v * _SMALL[unit]
        elif unit in _BIG:
            total += (section + v) * _BIG[unit]
            section = 0.0
        else:
            section += v
    # '5천억': 천 뒤에 바로 큰 단위가 붙는 표기
    return total + section


def _expand(text: str) -> str:
    """'5천억' '2천만' 처럼 숫자 없이 이어지는 단위를 풀어 쓴다 → '5000억'"""
    text = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s*천\s*(\d{1,3})\s*(?=조|억|만)",
                  lambda m: f"{int(float(m[1].replace(',', '')) * 1000) + int(m[2])}", text)
    return re.sub(r"(\d[\d,]*(?:\.\d+)?)\s*(천|백)\s*(?=조|억|만)",
                  lambda m: f"{float(m[1].replace(',', '')) * _SMALL[m[2]]:g}", text)


def _kind(unit: str) -> str:
    unit = re.sub(r"\s", "", unit)
    return "%" if unit in ("%", "%p", "%포인트", "퍼센트", "퍼센트포인트") else unit


def key_numbers(text: str) -> list[dict]:
    text = _expand(text)
    out = []
    for m in KEY_NUM_RE.finditer(text):
        v = parse_number(m.group(1))
        out.append({"text": re.sub(r"\s+", " ", m.group(0)).strip(), "value": v, "kind": _kind(m.group(2)),
                    "pos": m.start(), "ctx": text[max(0, m.start() - 12):m.end() + 12]})
    return out


def is_aggregate(n: dict) -> bool:
    """한 사람·한 상품의 값일 수 없는 큰 수 (1,000억 원 이상, 10만 명·가구·건 이상)"""
    return (n["kind"] == "원" and n["value"] >= 1e11) or (n["kind"] in ("명", "가구", "세대", "건") and n["value"] >= 1e5)


def _all_values(text: str) -> set:
    """출처 글에 나온 모든 수 (단위가 달라도 값으로 비교)"""
    text = _expand(html.unescape(text))
    vals = set()
    for m in re.finditer(_NUM, text):
        vals.add(round(parse_number(m.group(0)), 4))
        for num, _u in _PART_RE.findall(m.group(0)):
            vals.add(round(float(num.replace(",", "")), 4))
    return vals


def _match(n: dict, vals: set) -> bool:
    tol = 0.03 if _HEDGE.search(n["ctx"]) else 0.0005
    v = abs(n["value"])
    return any(abs(v - abs(x)) <= max(v * tol, 1e-6) for x in vals)


def fetch_page(url: str) -> str:
    """기사·공식 페이지 글자만. 못 열면 빈 문자열."""
    import requests
    if urlsplit(url).netloc.endswith("news.google.com"):
        return ""  # 구글뉴스 중간 주소는 본문이 없음
    try:
        r = requests.get(url, timeout=12, headers={"User-Agent": "Mozilla/5.0 news-auto-blog/1.0"})
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return ""
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding
        t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", r.text)
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
        return t if len(t) > 300 else ""
    except Exception:
        return ""


class Sources:
    """한 회차의 근거 자료: 기사 요약 + 시세·일정 파일 + (필요할 때만) 기사 원문"""

    def __init__(self, batch_path: Path, batch: dict, fetch: bool = True):
        self.fetch = fetch
        self.cache_path = batch_path.with_name(batch_path.stem + "-pages.json")
        self.pages = json.loads(self.cache_path.read_text(encoding="utf-8")) if self.cache_path.exists() else {}
        self.items = {norm_url(i["link"]): f"{i['title']} {i.get('summary', '')}" for i in batch["items"]}
        extra = ""
        for suffix in ("-market.json", "-calendar.json"):
            p = batch_path.with_name(batch_path.stem + suffix)
            if p.exists():
                extra += " " + p.read_text(encoding="utf-8")
        self.data_vals = _all_values(extra)

    def load(self, urls: list[str]):
        todo = [u for u in urls if norm_url(u) not in self.pages]
        if not self.fetch or not todo:
            return
        with ThreadPoolExecutor(6) as ex:
            for u, t in zip(todo, ex.map(fetch_page, todo)):
                self.pages[norm_url(u)] = t
        self.cache_path.write_text(json.dumps(self.pages, ensure_ascii=False), encoding="utf-8")

    def text(self, url: str) -> str:
        k = norm_url(url)
        return self.items.get(k, "") + " " + self.pages.get(k, "")


_STOP = {"전체", "기준", "대상", "규모", "금액", "평균", "올해", "내년", "작년", "지난해", "이번", "국내", "모든", "합계", "총"}


def _tokens(s: str) -> list[str]:
    toks = re.findall(r"[가-힣A-Za-z0-9]{2,}", s)
    return [re.sub(r"(?:으로|에서|에게|까지|부터|은|는|이|가|을|를|의|에|로|과|와|도)$", "", t) if len(t) > 2 else t
            for t in toks if t not in _STOP]


def _mentions(target: str, text: str) -> bool:
    toks = _tokens(target)
    flat = re.sub(r"\s", "", text)
    return not toks or any(t in flat for t in toks)


def load_facts(path: Path) -> tuple[list, str]:
    if not path.exists():
        return [], "수치 근거 파일(.facts.json)이 없음"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        facts = data["facts"] if isinstance(data, dict) else data
        assert isinstance(facts, list) and all(isinstance(f, dict) for f in facts)
        return facts, ""
    except Exception as ex:
        return [], f"수치 근거 파일 형식 오류: {ex}"


def check_numbers(body: str, tables_text: str, sources_part: str, facts: list, src: Sources) -> tuple[list, list]:
    """(오류, 경고). body 는 [출처] 앞까지의 본문."""
    errs, warns = [], []
    urls = re.findall(r"https?://[^\s)\]>\"']+", sources_part)
    listed = {norm_url(u) for u in urls}

    parsed = []
    for f in facts:
        nums = key_numbers(str(f.get("value", ""))) or \
            [{"value": v, "kind": "", "ctx": ""} for v in _all_values(str(f.get("value", "")))]
        parsed.append((f, nums))
        name = f"'{f.get('value')}'"
        scope, link = f.get("scope"), str(f.get("source", ""))
        if scope not in SCOPES:
            errs.append(f"수치 근거 {name}: scope 는 {' / '.join(SCOPES)} 중 하나")
        if scope == "계산 예시":
            if not f.get("formula"):
                errs.append(f"수치 근거 {name}: 계산 예시는 formula(계산식)가 필요")
        elif link not in ("market", "calendar") and norm_url(link) not in listed:
            errs.append(f"수치 근거 {name}: 출처가 [출처] 목록에 없음 ({link[:60]})")
        elif link not in ("market", "calendar"):
            # 인용문이 그 수치의 것이어야 한다 (다른 문장을 붙여 두면 범위를 확인할 수 없음)
            quote = str(f.get("quote", ""))
            units = [n for n in nums if n["kind"]]
            if any(not _match(n, _all_values(quote)) for n in units):
                errs.append(f"수치 근거 {name}: quote 에 그 숫자가 없음 → 숫자가 나온 원문 문장을 옮겨 적어야 함")
            elif any(is_aggregate(n) for n in units) and not _mentions(str(f.get("target", "")), quote):
                errs.append(f"수치 근거 {name}: quote 에 '{f.get('target')}' 이 없어 누구의 숫자인지 확인 안 됨")

    paras = [p for p in re.split(r"\n\s*\n", body) if p.strip()]
    blocks = []  # (글, 앞 문단까지 포함한 문맥)
    for i, p in enumerate(paras):
        blocks.append((p, "\n".join(paras[max(0, i - 2):i + 1])))
    if tables_text:
        blocks.append((tables_text, tables_text + "\n" + body))

    def find_fact(n):
        return next((f for f, ns in parsed if any(
            abs(x["value"] - n["value"]) <= max(n["value"] * 0.0005, 1e-6) and (not x["kind"] or x["kind"] == n["kind"])
            for x in ns)), None)

    todo = [(n, ctx) for text, ctx in blocks for n in key_numbers(text)]
    summary_vals = set().union(*[_all_values(src.items.get(u, "")) for u in listed]) if listed else set()
    if any(not _match(n, src.data_vals) and not _match(n, summary_vals) for n, _ in todo):
        src.load(urls)
    vals = {u: _all_values(src.text(u)) for u in listed}
    unread = [u for u in listed if not src.pages.get(u) and "finance.yahoo" not in u and "forexfactory" not in u]

    # 작은 수치는 글에서 한 번만 주인을 밝히면 되고(매번 요구하면 문장이 어색해짐), 큰 수치는 나올 때마다 밝혀야 한다
    named = {(n["value"], n["kind"]) for n, ctx in todo
             if (f := find_fact(n)) and _mentions(str(f.get("target", "")), ctx)}
    seen = set()
    for n, ctx in todo:
        key = (n["value"], n["kind"])
        fact = find_fact(n)
        # 범위 검사: 수치의 주인(target)이 그 수치가 놓인 문단 근처에 나와야 한다
        if fact and fact.get("target") and fact.get("scope") != "계산 예시" and not _mentions(str(fact["target"]), ctx) \
                and (is_aggregate(n) or (key not in named and key not in seen)):
            errs.append(f"수치 '{n['text']}' 의 범위가 불분명: 근거는 '{fact['target']}' 값인데 그 문단에 그 말이 없음")
        if key in seen:
            continue
        seen.add(key)
        if fact and fact.get("scope") == "계산 예시":
            if not re.search(r"예를 들|가정|계산|라면|빌리|단순", ctx):
                errs.append(f"수치 '{n['text']}' 은 계산 예시인데 본문에 가정·예시라는 말이 없음")
            continue
        if _match(n, src.data_vals):
            continue
        if is_aggregate(n):
            if not fact:
                errs.append(f"큰 수치 '{n['text']}' 의 범위(전체 규모인지)를 .facts.json 에 적어야 함")
                continue
            if fact.get("scope") not in ("전체 규모", "개별 상품·기관"):
                errs.append(f"수치 '{n['text']}' 은 1인·1건 값이 될 수 없는 크기인데 scope 가 '{fact.get('scope')}'")
        # 근거가 지정됐으면 그 출처에서, 아니면 [출처]에 적은 글 전체에서 찾는다
        link = norm_url(str(fact.get("source", ""))) if fact and str(fact.get("source", "")).startswith("http") else ""
        pool = vals.get(link, set()) if link else set().union(*vals.values()) if vals else set()
        if _match(n, pool):
            continue
        blocked = (link in unread) if link else bool(unread)
        quote_ok = bool(fact) and _match(n, _all_values(str(fact.get("quote", ""))))
        if blocked and quote_ok:
            warns.append(f"수치 '{n['text']}': 원문을 자동으로 열 수 없어 인용문으로만 확인")
        else:
            errs.append(f"수치 '{n['text']}' 을 출처에서 찾을 수 없음 → 삭제하거나 확인된 값으로 교체")
    return errs, warns


# ── 3) 중복 ──────────────────────────────────────────────
GENERIC_TAGS = {re.sub(r"\W", "", t).lower() for t in (
    "생활정보 생활 경제 일상 시사 오늘의브리핑 뉴스 경제뉴스 생활경제 재테크 절약 연말정리 연말 소비자정보 직장인상식 세금상식 "
    "금융상식 주식용어 가계부 고용노동부 국세청 급전 정부지원금 지원금 신청방법 대출 대출이자 대출금리 보험료절약 세금 "
    "미국증시 뉴욕증시 뉴욕증시마감 미국증시마감 나스닥 다우 SP500 원달러환율 국제유가 국채금리 미국국채금리 코스피").split()}


def _norm(s: str) -> str:
    return re.sub(r"[^가-힣a-z0-9]", "", s.lower())


def draft_meta(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8")
    g = lambda k: (re.search(rf"^\[{k}\]\s*\n(.+)", raw, re.M) or [None, ""])[1].strip()  # noqa: E731
    tags = [_norm(t) for t in g("태그").split() if t.startswith("#")]
    return {"stamp": path.stem[:15], "platform": path.stem[16:], "title": g("제목"), "category": g("카테고리"),
            "tags": [t for t in tags if t and t not in GENERIC_TAGS and not re.fullmatch(r"20\d\d년?", t)]}


def recent_metas(platform: str, before: str, days: int = 7) -> list[dict]:
    """before(YYYY-MM-DD-HHMM) 이전 days 일 동안 나간 같은 플랫폼 초안"""
    start = (dt.datetime.strptime(before[:10], "%Y-%m-%d") - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    return [draft_meta(p) for p in sorted(DRAFTS.glob(f"*-{platform}.txt"))
            if start <= p.stem[:10] and p.stem[:15] < before]


def _bigrams(s: str) -> set:
    s = _norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def overlap(a: dict, b: dict) -> str:
    """겹치면 이유, 아니면 빈 문자열"""
    A, B = _bigrams(a["title"]), _bigrams(b["title"])
    sim = len(A & B) / len(A | B) if A and B else 0
    if sim >= 0.45:
        return f"제목이 비슷함({sim:.2f})"
    if a["category"] == "오늘의 브리핑" and b["category"] == "오늘의 브리핑":
        return ""  # 브리핑끼리는 증시 마감일로 판단
    shared = set(a["tags"]) & set(b["tags"])
    # 핵심 키워드(첫 태그)가 상대 제목의 핵심이기도 하면 같은 소재
    for x, y in ((a, b), (b, a)):
        if x["tags"] and len(x["tags"][0]) >= 3 and x["tags"][0] in _norm(y["title"]) and x["tags"][0] in _norm(x["title"]):
            return f"핵심 키워드 '{x['tags'][0]}' 가 겹침"
    return f"키워드 {len(shared)}개가 겹침({', '.join(sorted(shared)[:3])})" if len(shared) >= 2 else ""


def check_duplicate(path: Path, days: int = 7) -> list[str]:
    me = draft_meta(path)
    out = []
    for m in recent_metas(me["platform"], me["stamp"], days):
        why = overlap(me, m)
        if why:
            out.append(f"최근 {days}일 글과 소재 중복: {m['stamp'][:10]} '{m['title']}' — {why} → 다른 주제로 바꿔야 함")
    return out[:3]


def load_basis() -> dict:
    return json.loads(BASIS_FILE.read_text(encoding="utf-8")) if BASIS_FILE.exists() else {}


def basis_used(date: str, today: str = "") -> str:
    """이 마감일을 이미 다룬 브리핑의 회차 이름 (없으면 빈 문자열). 오늘 다시 돌린 회차는 세지 않는다."""
    return next((s for s, d in sorted(load_basis().items()) if d == date and s[:10] != today), "")


def record_basis(stamp: str, date: str):
    data = load_basis()
    data[stamp] = date
    BASIS_FILE.write_text(json.dumps(dict(sorted(data.items())[-60:]), ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8")


# ── 4) 태그 ──────────────────────────────────────────────
def normalize_tags(line: str) -> str:
    """한글·영문·숫자만 남긴다. '#S&P500' → '#SP500', '#K-패스' → '#K패스'. 중복 제거, 최대 10개."""
    out = []
    # '#미국 증시 #환율' 처럼 태그 안에 공백이 있어도 # 기준으로 자른다
    for t in line.split("#"):
        if re.search(r"\d\.\d", t):  # '0.75%p' 는 기호를 빼면 '075p' 로 뜻이 달라지므로 버린다
            continue
        t = re.sub(r"[^0-9A-Za-z가-힣_]", "", html.unescape(t))
        if t and t.lower() not in [x.lower() for x in out]:
            out.append(t)
    return " ".join("#" + t for t in out[:10])


def fix_tags_in_file(path: Path) -> bool:
    raw = path.read_text(encoding="utf-8")
    m = re.search(r"(^\[태그\]\s*\n)(.+)", raw, re.M)
    if not m:
        return False
    new = normalize_tags(m.group(2))
    if new == m.group(2).strip():
        return False
    path.write_text(raw[:m.start(2)] + new + raw[m.end(2):], encoding="utf-8", newline="\n")
    return True
