import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache

from rapidfuzz import fuzz

from ...cleaning import engine
from ...cleaning.arabic import match_key

MILS = Decimal("0.001")
BLOCKED = {"en": "Confirm the file type first: Idrak isn't sure what this file is "
                 "(sales, customers, products, supplier prices or a generic table). "
                 "Choose it on the column mapping step, then clean again.",
           "ar": "أكّد نوع الملف أول: إدراك مش متأكد شو هالملف "
                 "(مبيعات، زبائن، أصناف، أسعار موردين أو جدول عام). "
                 "اختاره بخطوة ربط الأعمدة وبعدين نظّف من جديد."}
IMPORTED = {"en": "This file is already imported.", "ar": "هذا الملف مستورد من قبل."}
_SKU_PLACEHOLDERS = {"", "0", "00", "000", "NA", "N/A", "NONE", "NULL", "-", "--", "#N/A"}


class SkippedRow(Exception):
    def __init__(self, reason: str, reason_ar: str, row_index: int | None = None):
        self.reason = reason
        self.reason_ar = reason_ar
        self.row_index = row_index
        super().__init__(reason)


def whole(value) -> str:
    return f"\u2068{value}\u2069"


@lru_cache(maxsize=200_000)
def number(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=200_000)
def money(v) -> Decimal | None:
    try:
        return Decimal(str(v)).quantize(MILS, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return None


def to_mils(v: Decimal) -> Decimal:
    return v.quantize(MILS, rounding=ROUND_HALF_UP)


def rowcount(res) -> int:
    try:
        return int(str(res).split()[-1])
    except (ValueError, IndexError):
        return 0


def digits(value) -> str:
    return re.sub(r"\D", "", value)


def valid_barcode(value: str) -> bool:
    d = digits(value)
    return 8 <= len(d) <= 14 and len(set(d)) > 1


def sku_key(value: str | None) -> str:
    k = re.sub(r"\s+", "", str(value or "")).upper()
    if k in _SKU_PLACEHOLDERS or len(k) < 2 or set(k) <= {"0"}:
        return ""
    return k


def same_person(stored: str | None, given: str | None, phone: str | None = None) -> bool:
    a, b = str(stored or "").strip(), str(given or "").strip()
    ph = str(phone or "").strip()
    if not a or not b or a == ph or b == ph:
        return True
    ka, kb = match_key(a), match_key(b)
    if not ka or not kb or ka == kb:
        return True
    return engine.subset_match(ka, kb) or fuzz.token_sort_ratio(ka, kb) >= 85
