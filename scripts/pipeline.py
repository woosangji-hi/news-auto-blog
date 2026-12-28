#!/usr/bin/env python3
"""회차별 파이프라인: 수집 → Claude Code 초안 작성 → 검증 → 복붙 키트 → 알림 → (선택) git push

회차는 config/settings.yaml 의 slots 에 정의되어 있다. 실행 시각(한국 시간)으로 회차를 고르거나 --slot 으로 지정한다.

  python scripts/pipeline.py                      # 지금 시각에 맞는 회차 실행
  python scripts/pipeline.py --slot brief         # 08시 오늘의 브리핑 회차를 지금 실행
  python scripts/pipeline.py --slot noon --dry-run   # 수집만
  python scripts/pipeline.py --git-push           # 개인 서버에서: 결과를 커밋·푸시
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gates  # noqa: E402
import seo  # noqa: E402
import stats  # noqa: E402
from common import KST, ROOT, load_yaml, settings  # noqa: E402

try:  # 로컬 실행 시 .env 자동 로드 (없어도 됨)
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

PY = sys.executable
PLATFORM_KO = {"naver": "네이버", "tistory": "티스토리"}
SLOT_TITLE = {"brief": "08시 오늘의 브리핑", "noon": "12시 정보글(경제)", "evening": "17시 정보글(생활)"}

TOPIC_RULES = {
    "us_brief": "- 제목은 '핵심 이슈 키워드 + 실제 마감 날짜': 예) 뉴욕증시 반도체 급락 이유, 12월 28일 마감 (날짜는 시세 파일의 마감일)\n"
                "  제목의 이슈는 **그 마감일에 실제로 있었던 일**이어야 한다. 마감 뒤에 나온 소식·선물 움직임은 본문에서만 다룬다.\n"
                "- 간밤 미국 증시 마감을 다룬다. 시세 파일 숫자를 중심으로, 기사에서 움직임의 이유를 찾는다.",
    "시사": "- 오늘 올라온 정책·제도·사회 이슈 중 생활 영향이 큰 것 1~2개를 고른다 (사건사고·정치 공방 제외).",
    "경제": "- 금리·물가·환율·부동산·기업·고용 중 오늘 가장 중요한 경제 이슈 1~2개를 고른다.",
    "일상": "- 기사 중 생활 밀착 정보(지원금·혜택 신청, 절약, 장바구니 물가, 세금·공과금 일정 등)를 골라 생활 정보형으로 쓴다.\n"
            "- 블로그 주인의 경험을 지어내지 않는다. 생활 정보 기사가 없으면 경제·사회 기사 중 생활 영향이 큰 것을 생활 관점으로 풀어 쓴다.",
}
_INFO_COMMON = (
    "- 뉴스 요약이 아니라 **검색해서 찾아 읽는 정보글** 1편을 쓴다 (CLAUDE.md '정보글'). 오늘 기사는 시의성 있는 계기로만 쓴다.\n"
    "- 위 '최근에 쓴 초안 제목'과 겹치는 주제·각도는 피한다.\n"
    "- 한도·세율·금리·조건·신청 기간 같은 숫자와 사실은 기사 또는 WebFetch로 연 **공식 페이지**(정부·공공기관 .go.kr/.or.kr,\n"
    "  한국거래소 krx.co.kr 등)에서 확인한 것만 쓴다. 확인 못 한 내용은 **언급 자체를 하지 않는다**\n"
    "  (\"확인하지 못했다\"고 쓰면 발행이 막힌다). WebFetch는 최대 5건.\n"
    "- 출처 링크는 기사 목록의 link 또는 실제로 연 공식 페이지 주소만.\n"
    "- **핵심 내용이 PDF·첨부파일에만 있거나 페이지가 막혀서 확인이 안 되면 그 주제는 바로 버리고**, 기사나 웹페이지로\n"
    "  확인되는 다른 주제로 바꾼다. 어떤 경우에도 질문하거나 파일 없이 끝내지 않고, 확인된 사실로 두 초안을 반드시 쓴다.\n"
)
TOPIC_RULES["info_money"] = _INFO_COMMON + (
    "- 주제 범위(돈·금융): ETF·ISA·연금저축·IRP, 예적금·파킹통장 고르는 법, 대출 금리·DSR, 청약, 연말정산·종합소득세,\n"
    "  해외주식·배당 세금, 환전, 금리·환율이 내 지갑에 미치는 영향 같은 '방법·비교·정리'형. 지금 시기에 검색이 많은 주제 우선.\n"
    "- **검색 의도형**으로 쓴다: 신청 방법·대상·기한 / 계산법 / A vs B 비교 / 체크리스트 중 하나. 제목에도 그 말이 들어간다.\n"
    "- 특정 상품 매수 권유 금지. 상품은 비교·정리만.")
TOPIC_RULES["evergreen"] = _INFO_COMMON + (
    "- **에버그린 글**이다. 오늘 뉴스나 증시 마감 이야기가 아니라, 몇 달 뒤에도 검색될 계산법·신청법·비교·기준 정리를 쓴다.\n"
    "- 주제는 아래 후보에서 **하나를 고른다** (위에서부터 우선, 공식 페이지로 핵심 숫자가 확인되는 것):\n{{EVERGREEN}}\n"
    "- 근거는 오늘 기사 목록보다 공식 페이지(.go.kr/.or.kr)를 WebFetch 로 열어 확인한 값을 우선한다. 계산법 글은 계산 예시 표를 넣는다.\n"
    "- 특정 상품 매수·가입 권유 금지.")
TOPIC_RULES["info_life"] = _INFO_COMMON + (
    "- 주제 범위(생활): 지원금·바우처·환급 신청법, 공과금·통신비·보험료·난방비 절약, 교통·문화 할인, 바뀌는 생활 제도,\n"
    "  계절·연말연시에 필요한 생활 정보. '누가 / 얼마 / 언제까지 / 어디서 신청' 이 한눈에 보이게.\n"
    "- **기한이 다가온 것 우선**: 마감 임박 > 곧 시행 > 신청형 > 혜택형. 제목에 기한이나 시행일을 넣는다\n"
    "  (예: '12월 31일까지', '1월부터'). 이미 지난 기한은 쓰지 않는다.\n"
    "- 블로그 주인의 경험을 지어내지 않는다 (\"이런 분이라면 확인해 보세요\" 식).")


def run(cmd: list, **kw) -> int:
    print("$", " ".join(str(c) for c in cmd[:4]), "..." if len(cmd) > 4 else "", flush=True)
    return subprocess.run(cmd, cwd=ROOT, **kw).returncode


def pick_slot(slots: dict, hour: int) -> str | None:
    for name, s in slots.items():
        lo, hi = s["hours"]
        if lo <= hour < hi:
            return name
    return None


def recent_titles(n: int = 8) -> str:
    files = sorted((ROOT / "drafts").glob("*.txt"), reverse=True)[:n]
    lines = []
    for p in files:
        txt = p.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(txt):
            if line.strip() == "[제목]" and i + 1 < len(txt):
                lines.append(f"- {p.stem}: {txt[i + 1].strip()}")
                break
    return "\n".join(lines) or "- (아직 없음)"


def blocked_topics(stamp: str) -> str:
    """최근 7일에 쓴 핵심 키워드 — 다시 쓰면 검증기가 막으므로 미리 알려 준다"""
    kws = sorted({m["tags"][0] for p in PLATFORM_KO for m in gates.recent_metas(p, stamp) if m["tags"]})
    return "\n- **최근 7일 핵심 키워드 (같은 소재로 쓰면 발행이 막힘):** " + ", ".join(kws) if kws else ""


def evergreen_list(stamp: str) -> str:
    topics = seo.evergreen_topics(stamp)
    return "\n".join(f"  - {t['title']}" for t in topics) or "  - (후보를 다 썼음: 계산법·비교·신청법 중 새 주제를 직접 고른다)"


def base_url() -> str:
    cfg = load_yaml(ROOT / "site" / "_config.yml")
    return (cfg.get("url") or "").rstrip("/") + (cfg.get("baseurl") or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", default="auto")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--git-push", action="store_true")
    ap.add_argument("--skip-notify", action="store_true")
    ap.add_argument("--sources", help="출처 파일 강제 지정 (테스트용)")
    ap.add_argument("--outbox", help="알림을 바로 보내지 않고 이 파일에 남김 (GitHub Actions: 배포 후 정해진 시각에 send.py 로 전송)")
    args = ap.parse_args()

    cfg = settings()
    slots = cfg["slots"]
    now = dt.datetime.now(KST)
    slot_name = pick_slot(slots, now.hour) if args.slot == "auto" else args.slot
    if slot_name not in slots:
        print(f"이 시각({now:%H:%M})에 해당하는 회차가 없습니다. --slot 으로 지정하세요: {', '.join(slots)}")
        return 0
    slot = slots[slot_name]
    kind = slot["kind"]
    stamp = now.strftime("%Y-%m-%d-%H%M")
    print(f"== {SLOT_TITLE.get(slot_name, slot_name)} 회차 ({stamp})")
    if now.weekday() in slot.get("skip_weekdays", []) and args.slot == "auto":
        print(f"{'월화수목금토일'[now.weekday()]}요일은 이 회차를 쉽니다 (settings.yaml skip_weekdays).")
        return 0
    weekly = kind == "us_brief" and now.weekday() == 0  # 월요일: 이번 주 주요 일정 추가

    raw_dir = ROOT / "data" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    batch = raw_dir / f"{stamp}.json"

    # 성과 기록: 텔레그램 답장을 읽어 저장하고, 월요일 12시에는 지난주 리포트를 만든다 (실패해도 글 발행은 계속)
    stat_msgs = []
    if not args.dry_run:
        try:
            stats.sync_posts()
            notes = stats.take_notes()
            if notes:
                stat_msgs.append(["--notice", "✅ 기록했어요\n" + "\n".join(notes)])
            if slot_name == "noon" and now.weekday() == 0:
                stat_msgs.append(["--notice", stats.save_weekly(now.date())])
            if slot_name == ("noon" if now.weekday() == 6 else "brief"):  # 그날 첫 회차 (일요일은 브리핑이 쉼)
                stat_msgs.append(["--notice", stats.ASK])
            for m in stat_msgs:
                print("[성과 안내]", m[1])
        except Exception as ex:
            print(f"[WARN] 성과 기록 실패: {ex.__class__.__name__}: {ex}")

    # 0) 증시 마감 재탕 방지: 이미 다룬 마감일이면 월요일은 '이번 주 일정' 글로, 다른 날은 에버그린 정보글로 바꾼다
    market, basis, schedule_only = None, "", False
    calendar = None
    slot_title = SLOT_TITLE.get(slot_name, slot_name)
    if kind == "us_brief":
        market = raw_dir / f"{stamp}-market.json"
        run([PY, "scripts/market.py", "--out", market])
        md = json.loads(market.read_text(encoding="utf-8")) if market.exists() else {}
        basis = next((i["date"] for i in md.get("items", []) if i["symbol"] == "^GSPC"), "")
        used = gates.basis_used(basis, stamp[:10]) if basis else ""
        if weekly:
            calendar = raw_dir / f"{stamp}-calendar.json"
            run([PY, "scripts/calendar_week.py", "--out", calendar])
        if used:
            cal_ok = bool(calendar and calendar.exists()
                          and json.loads(calendar.read_text(encoding="utf-8")).get("ok"))
            if weekly and cal_ok:
                schedule_only = True
                print(f"{basis} 마감은 {used} 회차에서 이미 다룸 → '이번 주 일정' 글로 작성")
            else:
                print(f"{basis} 마감은 {used} 회차에서 이미 다룸(휴장) → 에버그린 정보글로 대체")
                kind, market, calendar, weekly = "info", None, None, False
                slot = {**slot, "theme": "evergreen", "sources": slots["noon"]["sources"],
                        "outputs": [{**o, "category": "경제"} for o in slot["outputs"]]}
                slot_title = "08시 정보글(휴장일 대체)"

    if slot_name == "noon" and now.weekday() in slot.get("evergreen_weekdays", []):
        slot = {**slot, "theme": "evergreen"}
        slot_title = "12시 에버그린 글(경제)"
    theme = "schedule" if schedule_only else slot.get("theme", "") if kind == "info" else ""

    # 1) 수집
    sources = args.sources or str(ROOT / slot["sources"])
    rc = run([PY, "scripts/collect.py", "fetch", "--out", batch, "--sources", sources])
    if rc == 3 and kind != "info":  # 정보글은 기사가 적어도 쓸 수 있음
        print("새 기사가 부족해 종료합니다 (정상).")
        return 0
    if rc != 0:
        return rc
    if weekly:
        # 이번 주 일정 기사(지난 3일치)를 기사 목록에 합쳐서, 한국 일정도 출처 링크와 함께 확인할 수 있게 한다
        week_batch = raw_dir / f"{stamp}-week.json"
        run([PY, "scripts/collect.py", "fetch", "--out", week_batch, "--window-hours", "72",
             "--sources", str(ROOT / "config" / "sources_week.yaml")])
        if week_batch.exists():
            main_b = json.loads(batch.read_text(encoding="utf-8"))
            have = {i["id"] for i in main_b["items"]}
            extra = [i for i in json.loads(week_batch.read_text(encoding="utf-8"))["items"] if i["id"] not in have]
            main_b["items"] += extra
            main_b["count"] = len(main_b["items"])
            batch.write_text(json.dumps(main_b, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"이번 주 일정 기사 {len(extra)}건 추가")
    if args.dry_run:
        print(f"[dry-run] 수집 결과: {batch}")
        return 0

    # 2) 초안 목록
    drafts = []  # (rel_path, platform, category)
    for o in slot["outputs"]:
        rel = f"drafts/{stamp}-{o['platform']}.txt"
        drafts.append((rel, o["platform"], o["category"]))
    post_rel = f"site/_posts/{now:%Y-%m-%d}-{now:%H%M}-{slot_name}-brief.md" if cfg.get("site_post") else None

    limits = cfg.get("drafts", {}).get(kind, {})
    draft_list = "\n".join(
        f"- `{rel}` — **{PLATFORM_KO[p]}판**, 카테고리 `{c}` (시각자료: `{rel[:-4]}.visuals.json`)"
        for rel, p, c in drafts)
    if post_rel:
        draft_list += f"\n- `{post_rel}` — 자체 사이트 글 (CLAUDE.md 사이트 글 형식, date: {now:%Y-%m-%d %H:%M:00 +0900})"
    if kind == "us_brief":
        # 주간 일정 글은 제목 규칙이 다르므로 마감 제목 지시를 뺀다
        topic_rule = TOPIC_RULES["us_brief"].split("\n", 2)[2] if schedule_only else TOPIC_RULES["us_brief"]
    elif kind == "info":
        topic_rule = TOPIC_RULES[slot["theme"]].replace("{{EVERGREEN}}", evergreen_list(stamp))
    else:
        topic_rule = TOPIC_RULES.get(drafts[0][2], "")
    market_line = (f"- 시세 파일: `{market.relative_to(ROOT).as_posix()}` (ok=false 면 시세 없이 기사 숫자만 사용. "
                   "출처 표기: Yahoo Finance)") if market else ""
    if calendar:
        market_line += (
            f"\n- **월요일 특별 구성** — 이번 주 경제 일정 파일: `{calendar.relative_to(ROOT).as_posix()}` (한국 시간, ★★★/★★ 중요도)\n"
            "  - 두 초안 모두 평소 브리핑(금요일 미국장 마감)은 6~8줄로 줄이고, `▶ 이번 주 주요 일정` 소제목을 추가한다.\n"
            "  - `[표2]` = 이번 주 주요 일정표. 열: 날짜(요일) | 시간(한국) | 국가 | 발표 | 중요도. 시간순 정렬, 최대 15행.\n"
            "    미국 지표 이름은 한국어로 (예: Core PCE Price Index m/m → 근원 PCE 물가지수(전월비), Prelim GDP q/q → GDP 속보치(전분기비)).\n"
            "  - 한국 일정(금통위, 수출입동향, 소비자물가, 주요 기업 실적·행사 등)은 기사 목록의 '이번주 주요 일정' 기사를 WebFetch로 열어\n"
            "    **기사에서 확인된 것만** 넣는다. 날짜·시간이 기사에 없으면 시간은 '미정'. 중요도는 금통위·물가·수출입 ★★★, 그 밖 ★★.\n"
            "  - 표 note: `출처: Forex Factory 경제 캘린더, <확인한 언론사>`. 본문에 ★★★ 일정 2~3개를 한 줄씩 왜 중요한지 설명.\n"
            "  - 일정 파일 ok=false 면 기사에서 확인된 일정만으로 표를 만들고, 그것도 없으면 일정 표는 뺀다.\n"
            "  - 확인된 한국 일정이 없으면 한국 일정 이야기를 아예 꺼내지 않는다 (\"확인하지 못해 뺐다\"고 쓰면 발행이 막힌다).")
    if schedule_only:
        market_line += (
            f"\n- **이번 글의 주인공은 이번 주 일정이다.** {basis} 미국 증시 마감은 지난 글에서 이미 다뤘다.\n"
            "  - 제목·요약·대표이미지에 지난 마감 등락을 쓰지 않는다. 제목은 '이번 주 경제 일정 + 핵심 이슈 + 날짜 범위'로.\n"
            "  - 지수 등락표와 5거래일 그래프를 만들지 않는다. 위의 `[표2]` 대신 이번 주 주요 일정표가 `[표1]` 이다.\n"
            "  - 지난 마감은 한 문장으로만 언급하고, 일정마다 왜 중요한지·내 돈에 무슨 영향인지를 풀어 쓴다.")

    prompt = (ROOT / "prompts" / "draft.md").read_text(encoding="utf-8")
    for k, v in {
        "NOW": now.strftime("%Y년 %m월 %d일 %H:%M"),
        "SLOT_TITLE": slot_title,
        "BATCH_PATH": batch.relative_to(ROOT).as_posix(),
        "MARKET_LINE": market_line,
        "RECENT_TITLES": recent_titles(40 if kind == "info" else 8) + (blocked_topics(stamp) if kind == "info" else ""),
        "TOPIC_RULE": topic_rule,
        "WEEKLY": stats.guidance() if kind == "info" else "",
        "DRAFT_LIST": draft_list,
        # 글자 수를 공백 포함으로 세어 짧게 쓰는 일이 잦아, 지시는 통과 기준보다 30% 넉넉하게 준다
        "MIN_CHARS": int(limits.get("min_chars", 800) * (1.3 if kind == "info" else 1)),
        "MAX_CHARS": limits.get("max_chars", 4000),
        "MIN_SOURCES": limits.get("min_sources", 2),
    }.items():
        prompt = prompt.replace("{{" + k + "}}", str(v))
    prompt_file = raw_dir / f"{stamp}-prompt.md"
    prompt_file.write_text(prompt, encoding="utf-8")

    claude = shutil.which("claude")
    if not claude:
        print("claude 명령을 찾을 수 없습니다. `npm install -g @anthropic-ai/claude-code` 로 설치하세요.")
        return 1
    cc = cfg["claude"]
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    total_cost = 0.0

    def call_claude(instruction_file: Path, tag: str) -> int:
        nonlocal total_cost
        cmd = [claude, "-p",
               f"{instruction_file.relative_to(ROOT).as_posix()} 파일을 읽고 그 지시를 그대로 수행하세요.",
               "--allowedTools", cc["allowed_tools"], "--max-turns", str(cc["max_turns"]),
               "--output-format", "json"]
        model = os.getenv("CLAUDE_MODEL") or cc.get("model")
        if model:
            cmd += ["--model", model]
        log_path = log_dir / f"claude-{stamp}-{tag}.json"
        try:
            with open(log_path, "w", encoding="utf-8") as log:
                rc = run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=cc["timeout_minutes"] * 60)
        except subprocess.TimeoutExpired:
            print(f"Claude 실행 시간 초과 ({cc['timeout_minutes']}분)")
            return 1
        try:
            res = json.loads(log_path.read_text(encoding="utf-8"))
            cost = float(res.get("total_cost_usd") or 0)
            total_cost += cost
            print(f"Claude[{tag}] 완료: turns={res.get('num_turns')} cost=${cost:.3f}")
            if res.get("is_error"):  # 실패 이유를 남겨 텔레그램 알림에 같이 보낸다
                why = str(res.get("result") or "")[:200]
                if res.get("api_error_status") == 401:
                    why = "Claude API 키가 만료됐거나 잘못됨 → 새 키를 GitHub Secrets 의 ANTHROPIC_API_KEY 에 다시 등록해야 함"
                elif "credit" in why.lower():
                    why = "Claude API 충전 잔액 부족 → console 에서 충전 필요"
                print(f"실패 이유: {why}")
                (log_dir / "fail_reason.txt").write_text(why, encoding="utf-8")
        except Exception:
            print(f"Claude[{tag}] 로그: {log_path}")
        if rc != 0:
            print(f"Claude 실행 실패 (exit {rc}) — 로그 확인: {log_path}")
        return rc

    report_json = raw_dir / f"{stamp}-validate.json"

    def validate(lenient: bool = False, final: bool = False) -> tuple[int, str, list]:
        for rel, _p, _c in drafts:  # 깨지는 태그(#S&P500 등)는 묻지 않고 바로 고친다
            if (ROOT / rel).exists() and gates.fix_tags_in_file(ROOT / rel):
                print(f"태그 정리: {rel}")
        cmd = [PY, "scripts/validate.py", "--batch", batch, "--report-json", report_json]
        if theme:
            cmd += ["--theme", theme]
        if lenient:
            cmd.append("--lenient")
        if final:
            cmd.append("--final")
        if post_rel:
            cmd += ["--post", post_rel]
        for rel, _p, c in drafts:
            cmd += ["--draft", f"{rel}|{c}|{kind}"]
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        print(r.stdout, r.stderr, sep="")
        failed = json.loads(report_json.read_text(encoding="utf-8")).get("failed", []) if report_json.exists() else []
        return r.returncode, r.stdout, failed

    if call_claude(prompt_file, "write") != 0:
        return 1

    # 3) 검증 — 실패하면 오류 목록을 주고 고치게 한 뒤 재검증
    rc, report, failed = validate()
    retries = int(cc.get("fix_retries", 1))
    for i in range(retries):
        if rc == 0:
            break
        fix_file = raw_dir / f"{stamp}-fix{i + 1}.md"
        targets = ", ".join(f"`{f}`" for f in failed)
        fix_file.write_text(
            "# 검증 실패 수정 지시\n\n"
            f"CLAUDE.md 규칙과 `{prompt_file.relative_to(ROOT).as_posix()}` 지시를 따라 {targets} "
            "(와 같은 이름의 .visuals.json, .facts.json)를 고친다.\n"
            f"자료: `{batch.relative_to(ROOT).as_posix()}`\n"
            "아래 오류(✗)를 모두 해결하고, 고친 부분 외의 내용은 유지한다. 다른 파일은 건드리지 않는다.\n"
            + ("\n**'파일이 없음' 오류가 있다 = 지난번에 초안을 쓰지 못했다.** 같은 주제를 다시 붙잡지 말고, 기사나 웹페이지(PDF 아님)로\n"
               "사실을 확인할 수 있는 **다른 주제를 골라 처음부터** 지정된 파일을 모두 쓴다. 질문하거나 파일 없이 끝내면 안 된다.\n"
               if "파일이 없음" in report else "")
            + ("\n**'소재 중복' 오류가 있다 = 최근 7일에 쓴 소재다.** 문장을 다듬지 말고, 겹치지 않는 **다른 주제를 골라**\n"
               "초안·visuals·facts 를 처음부터 새로 쓴다.\n" if "소재 중복" in report else "")
            + ("\n미완성 문구는 표현만 바꾸지 말고 그 주장을 지운다. 출처에 없는 수치는 지우거나 WebFetch 로 확인한 값으로 바꾼다.\n"
               if "미완성 문구" in report or "수치" in report else "")
            + f"\n```\n{report.strip()}\n```\n", encoding="utf-8")
        if call_claude(fix_file, f"fix{i + 1}") != 0:
            break
        rc, report, failed = validate(lenient=True, final=i == retries - 1)

    # 실패한 초안만 격리하고, 통과한 초안은 계속 진행
    rej = ROOT / "rejected" / stamp
    for f in failed:
        for p in (ROOT / f, (ROOT / f).with_suffix(".visuals.json"),
                  (ROOT / f).with_suffix(".facts.json")):
            if p.exists():
                rej.mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), rej / p.name)
    passed = [d for d in drafts if d[0] not in failed]
    if failed:
        rej.mkdir(parents=True, exist_ok=True)  # 초안 파일이 아예 없을 때도 기록은 남김
        shutil.copy(batch, rej / "batch.json")
        print(f"검증 실패 {len(failed)}건 → {rej.relative_to(ROOT)} 에 보관")
    if not passed and not (post_rel and post_rel not in failed):
        print(f"통과한 초안이 없어 발행 중단. 이번 회차 비용 ${total_cost:.3f}")
        return 1

    if kind == "us_brief" and basis and not schedule_only and passed:
        gates.record_basis(stamp, basis)

    # 4) 사용한 기사 기록 (다음 회차 중복 방지)
    run([PY, "scripts/collect.py", "mark", "--batch", batch])

    try:
        stats.sync_posts({Path(rel).stem: "brief" if kind == "us_brief" else theme or "info_money" for rel, _p, _c in passed})
    except Exception as ex:
        print(f"[WARN] 글 기록 실패: {ex.__class__.__name__}: {ex}")
    run([PY, "scripts/related.py", "--update-tistory"])  # 관련 글 링크용 발행 목록

    # 5) 복붙 키트 + 6) 알림 (--outbox 를 주면 바로 보내지 않고 목록만 남김 → send.py 가 정해진 시각에 전송)
    messages = []
    for rel, platform, category in passed:
        stem = Path(rel).stem
        kit_url = ""
        if run([PY, "scripts/render_kit.py", "--naver", rel]) == 0:
            kit_url = f"{base_url()}/kit/{stem}/"
        else:
            print(f"발행 키트 생성 실패 — {rel} 은 텍스트만 전송합니다")
        messages.append(["--file", rel, "--platform", PLATFORM_KO[platform], "--category", category,
                         "--slot", slot_title,
                         "--kit-dir", f"site/kit/{stem}", "--kit-url", kit_url])
    send_at = slot.get("send_at")  # "08:10"
    send_at_iso = (now.replace(hour=int(send_at[:2]), minute=int(send_at[3:]), second=0, microsecond=0).isoformat()
                   if send_at else now.isoformat())
    # 한쪽만 빠지면 조용히 넘어가지 않고 이유와 함께 알린다
    reasons = json.loads(report_json.read_text(encoding="utf-8")).get("reasons", {}) if report_json.exists() else {}
    for rel, platform, _c in drafts:
        if rel in failed:
            why = " / ".join(reasons.get(rel, [])[:2]) or "검증 실패"
            messages.append(["--notice", f"⚠️ [{PLATFORM_KO[platform]}] {slot_title} 글은 "
                                         f"검사를 통과하지 못해 이번엔 안 갑니다.\n이유: {why}"])
    if slot_name == "brief" and now.weekday() == 0:
        for p in seo.pillars_due(now.date()):
            messages.append(["--notice", f"🔁 대표 글 갱신할 때: '{p['name']}' (마지막 갱신 {p['updated']}). 새 글을 올리지 말고 "
                                         "기존 글의 수익률·분배율·세금 숫자를 새로 고쳐 주세요. 고친 뒤 config/pillars.yaml 의 updated 를 바꾸면 알림이 멈춥니다."])
    if slot_name == "noon" and now.weekday() == 0 and slot.get("theme") == "evergreen":
        left = len(seo.evergreen_topics(stamp, 999))
        if left < 10:
            messages.append(["--notice", f"📚 에버그린 주제가 {left}개 남았습니다. config/evergreen.yaml 에 주제를 더해 주세요 (Claude에게 '주제 늘려줘' 라고 하면 됩니다)."])
    messages += stat_msgs
    if args.outbox:
        Path(args.outbox).write_text(json.dumps({"send_at": send_at_iso, "messages": messages}, ensure_ascii=False),
                                     encoding="utf-8")
        print(f"알림 {len(messages)}건 대기 → {send_at_iso} 에 전송 ({args.outbox})")
    elif not args.skip_notify:
        for m in messages:
            run([PY, "scripts/notify.py", *m])

    # 7) (개인 서버용) 커밋·푸시
    if args.git_push:
        run(["git", "add", "site/_posts", "site/kit", "drafts", "data/seen.json"])
        if run(["git", "diff", "--cached", "--quiet"]) != 0:
            run(["git", "commit", "-m", f"{slot_name}: {stamp}"])
            if run(["git", "push"]) != 0:
                return 1

    print(f"완료: {', '.join(d[0] for d in passed)} · 이번 회차 비용 ${total_cost:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
