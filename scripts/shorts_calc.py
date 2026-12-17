"""쇼츠 공용 계산: 말하는 숫자와 화면 숫자가 항상 같도록 반올림·차이·배수를 한 곳에서 계산한다."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def rounded(q: dict) -> Decimal:
    """등락률(소수 둘째 자리)을 소수 첫째 자리로 사사오입. 부호 유지. 5.99 → 6.0, -1.15 → -1.2"""
    v = Decimal(f"{abs(q['change_pct']):.2f}").quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return -v if q["change_pct"] < 0 and v else v


def signed_pct(q: dict) -> str:
    """화면용: '+6.0%', '-0.7%', 보합은 '0.0%'. 금리(unit %)는 bp 표기를 그대로 쓴다."""
    if q["unit"] == "%":
        return q["change_text"]
    v = rounded(q)
    return f"{'+' if v > 0 else ''}{v}%"


def trim(v: Decimal) -> str:
    s = f"{v}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def diff_pp(a: dict, b: dict) -> str:
    """두 등락률의 차이(%p). 말하는(반올림한) 값끼리 뺀다: 6.0 - 3.4 = 2.6, 3.0 → '3'"""
    return trim(abs(rounded(a) - rounded(b)))


def ratio(a: dict, b: dict) -> tuple[str, bool] | None:
    """a 가 b 의 몇 배인지 → ('4', True=딱 떨어짐). 방향이 같고 2~15배일 때만. 기준이 너무 작으면(0.3% 미만) 배수가 부풀려져 쓰지 않는다."""
    x, y = rounded(a), rounded(b)
    if x * y <= 0 or abs(y) < Decimal("0.3"):
        return None
    r = (x / y).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if not 2 <= r <= 15:
        return None
    return trim(r), r * y == x
