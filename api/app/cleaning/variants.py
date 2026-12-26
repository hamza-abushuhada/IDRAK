from __future__ import annotations

import re
from functools import lru_cache

from .arabic import match_key, to_western_digits


def _keys(words: str) -> frozenset[str]:
    return frozenset(match_key(w) for w in words.split())


DEFAULT = _keys("regular normal standard original classic عادي عاديه اصلي كلاسيك")
LETTER_SIZES = _keys("xxs xs s m l xl xxl xxxl 2xl 3xl 4xl")
WORD_SIZES = _keys("small medium large mini maxi jumbo family single double صغير وسط متوسط كبير ميني ماكسي جامبو عائلي "
                   "عائليه فردي دبل سنجل صغيره كبيره")
EDITION = _keys("extra forte plus max junior kids kid baby men women man woman ladies lady boys girls light lite zero diet "
                "اكسترا فورت بلس ماكس جونيور اطفال طفل رجالي نسائي ولادي بناتي ولادي لايت زيرو دايت")
COLOURS = _keys("black white red blue green yellow beige grey gray brown pink navy olive purple orange maroon gold silver "
                "اسود ابيض احمر ازرق اخضر اصفر بيج رمادي بني وردي كحلي زيتي بنفسجي برتقالي خمري ذهبي فضي")
FORMS = _keys("tablet tablets tab tabs capsule capsules caps syrup suspension drops drop cream gel ointment spray ampoule "
              "injection sachet suppository lotion shampoo اقراص قرص حبوب كبسول كبسولات شراب نقط قطره كريم جل مرهم "
              "بخاخ امبول حقن اكياس تحاميل غسول")

_UNITS = {}
for _names, _base, _f in (("mg ملغ ملغم", "mg", 1), ("mcg ug", "mg", 0.001), ("g gm غم غرام جرام", "mg", 1000),
                          ("kg كغ كجم كيلو", "mg", 1_000_000), ("ml مل", "ml", 1), ("cl سل", "ml", 10),
                          ("l ltr liter litre لتر", "ml", 1000), ("iu", "iu", 1), ("%", "%", 1)):
    for _n in _names.split():
        _UNITS[match_key(_n) if _n != "%" else "%"] = (_base, _f)
_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(" + "|".join(sorted((re.escape(u) for u in _UNITS), key=len, reverse=True)) + r")(?![^\W\d_])")

JOINERS = _keys("و مع of and for with the a an")

Signature = tuple


@lru_cache(maxsize=50_000)
def signature(name: str) -> Signature:
    raw = to_western_digits(str(name or "")).lower().replace(",", ".")
    strengths = set()
    for num, unit in _UNIT_RE.findall(raw):
        base, factor = _UNITS[unit]
        strengths.add((base, round(float(num) * factor, 6)))
    rest = match_key(_UNIT_RE.sub(" ", raw)).split()
    words = [w for w in rest if w not in DEFAULT]
    known = FORMS | LETTER_SIZES | COLOURS | WORD_SIZES | EDITION | JOINERS
    return (frozenset(strengths),
            frozenset(w for w in words if w in FORMS),
            frozenset(w for w in words if w in LETTER_SIZES),
            frozenset(w for w in words if w in COLOURS),
            frozenset(w for w in words if w in WORD_SIZES),
            frozenset(w for w in words if w in EDITION),
            frozenset(w for w in words if len(w) <= 2 and w not in known))


def sig_compatible(a: Signature, b: Signature) -> bool:
    for x, y in zip(a[:4], b[:4]):
        if x and y and x != y:
            return False
    return a[4] == b[4] and a[5] == b[5] and a[6] == b[6]
