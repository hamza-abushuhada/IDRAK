"""What tells two names of one product apart: size, strength, form, colour, edition.

Fuzzy matching sees "Jacket L" and "Jacket XL" (or "Panadol" and "Panadol Extra",
a regular burger and a family one) as one name with a typo. They are different
things to sell, price and stock, so merging them silently corrupts the catalogue.

signature(name) pulls the distinguishing words out of a name; compatible() says
whether two names may still be the same product:

  strength  500 mg / 1 l / 5%      both present and different -> apart; one side silent -> fine
  code      a bare "A", "B", "V2"      a difference, or one side only, keeps them apart
  form      tablet / syrup / cream  same
  size      S M L XL, 4-5Y          same
  colour                            same
  edition   family, jumbo, extra, forte, kids, men, women...
            a difference, or one side only, keeps them apart ("regular" counts as none)

Pure functions over match_key() text, so they run on cleaned or raw names alike.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .arabic import match_key, to_western_digits


def _keys(words: str) -> frozenset[str]:
    return frozenset(match_key(w) for w in words.split())


# "Regular" says nothing: a plain burger and a "عادي" burger are one product.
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

# unit -> (base unit, factor): mass in mg, volume in ml, percent and iu as they are.
_UNITS = {}
for _names, _base, _f in (("mg ملغ ملغم", "mg", 1), ("mcg ug", "mg", 0.001), ("g gm غم غرام جرام", "mg", 1000),
                          ("kg كغ كجم كيلو", "mg", 1_000_000), ("ml مل", "ml", 1), ("cl سل", "ml", 10),
                          ("l ltr liter litre لتر", "ml", 1000), ("iu", "iu", 1), ("%", "%", 1)):
    for _n in _names.split():
        _UNITS[match_key(_n) if _n != "%" else "%"] = (_base, _f)
_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(" + "|".join(sorted((re.escape(u) for u in _UNITS), key=len, reverse=True)) + r")(?![^\W\d_])")

# Joiners and one-letter noise that say nothing about which product this is.
JOINERS = _keys("و مع of and for with the a an")

Signature = tuple  # (strengths, forms, letter sizes, colours, word sizes, editions, codes) as frozensets


@lru_cache(maxsize=50_000)
def signature(name: str) -> Signature:
    # Strengths are read before match_key turns "0.5" into "0 5".
    raw = to_western_digits(str(name or "")).lower().replace(",", ".")
    strengths = set()
    for num, unit in _UNIT_RE.findall(raw):
        base, factor = _UNITS[unit]
        strengths.add((base, round(float(num) * factor, 6)))
    rest = match_key(_UNIT_RE.sub(" ", raw)).split()
    words = [w for w in rest if w not in DEFAULT]
    # A bare one- or two-character token is a variant code, not a spelling slip:
    # "Milk Full Cream 1L A" and "… 1L B" scored 97% alike and were merged into one
    # product. Anything that short and standalone has to match for the names to be
    # the same thing (letter sizes and known words are already counted above).
    known = FORMS | LETTER_SIZES | COLOURS | WORD_SIZES | EDITION | JOINERS
    return (frozenset(strengths),
            frozenset(w for w in words if w in FORMS),
            frozenset(w for w in words if w in LETTER_SIZES),
            frozenset(w for w in words if w in COLOURS),
            frozenset(w for w in words if w in WORD_SIZES),
            frozenset(w for w in words if w in EDITION),
            frozenset(w for w in words if len(w) <= 2 and w not in known))


def sig_compatible(a: Signature, b: Signature) -> bool:
    # Both sides state it and disagree: different products. One side silent: same.
    for x, y in zip(a[:4], b[:4]):
        if x and y and x != y:
            return False
    # Sizes written as words, editions and bare variant codes: "family", or a trailing
    # "A", next to nothing is already a different product.
    return a[4] == b[4] and a[5] == b[5] and a[6] == b[6]


def compatible(a: str, b: str) -> bool:
    return sig_compatible(signature(a), signature(b))
