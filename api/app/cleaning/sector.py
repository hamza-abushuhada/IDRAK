"""Which kind of business a file comes from, and what that changes in cleaning.

The same cleaning rules cannot serve a grocery, a restaurant, a pharmacy and a
clothes shop: a grocery's 3250 next to 3.25 is fils, a jacket's 150 is dinars; an
expiry date missing from a pharmacy sale is a problem, from a shirt it is normal.
detect() reads the headers and the first rows and names the sector; the user can
change it before cleaning. PACKS holds what each sector switches on.

  fils     "statistical": each amount is judged against its product's other rows
           (a grocery's mixed units); "explicit": nothing is converted unless the
           cell says fils or the import setting does; suspicious amounts are only
           flagged, never changed.
  expiry   a missing expiry date is a quality problem (pharmacy, supermarket).

"general" keeps the pre-sector behaviour exactly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .arabic import clean_text, is_null, match_key, to_western_digits

SECTORS = ("supermarket", "restaurant", "pharmacy", "clothing", "general")
SECTOR_KEY = "__idrak_sector__"  # inside uploads.mapping, like the confirmed file type
LABELS = {"supermarket": ("Supermarket / grocery", "سوبرماركت / بقالة"), "restaurant": ("Restaurant / café", "مطعم / كافيه"),
          "pharmacy": ("Pharmacy", "صيدلية"), "clothing": ("Clothing & shoes", "ألبسة وأحذية"),
          "general": ("General trade", "تجارة عامة")}
SAMPLE_ROWS = 25
OWN_TYPE = "own_type"  # signal: taken from the shop's settings, not from the file
MIN_SCORE = 3.0   # below this nothing is clear enough: general
MARGIN = 1.0      # the winner must lead the runner-up by this much
STRONG = 5.0      # what a file needs to be read as another type than the shop's own


@dataclass(frozen=True)
class Pack:
    fils: str
    expiry: bool


PACKS = {"supermarket": Pack("statistical", True), "general": Pack("statistical", False),
         "restaurant": Pack("explicit", False), "pharmacy": Pack("explicit", True), "clothing": Pack("explicit", False)}


def pack(sector: str | None) -> Pack:
    return PACKS.get(sector or "general", PACKS["general"])


INDUSTRY_SECTOR = {"minimarket": "supermarket", "grocery": "supermarket", "supermarket": "supermarket", "pharmacy": "pharmacy",
                   "restaurant": "restaurant", "cafe": "restaurant", "bakery": "restaurant", "fashion": "clothing",
                   "clothing": "clothing"}


def from_industry(industry: str | None) -> str | None:
    return INDUSTRY_SECTOR.get((industry or "").strip().lower())


# ── Signals ──────────────────────────────────────────────────────────────────
# Header words (match_key form, no leading "ال"), per sector, with weights.
HEADER_WORDS: dict[str, dict[str, float]] = {
    "clothing": {"مقاس": 3, "قياس": 2, "size": 3, "لون": 2, "color": 2, "colour": 2, "موسم": 2, "season": 2, "موديل": 1.5},
    "restaurant": {"طاوله": 3, "table": 3, "نوع طلب": 3, "order type": 3, "وجبه": 2, "meal": 2, "مطبخ": 2, "kitchen": 2,
                   "توصيل": 1.5, "delivery": 1.5, "سفري": 1.5, "صاله": 1.5, "نادل": 2, "waiter": 2, "هدر": 1.5},
    "pharmacy": {"تشغيله": 3, "batch": 3, "lot": 2, "تركيز": 3, "strength": 3, "dosage": 3, "جرعه": 3, "تامين": 3, "insurance": 3,
                 "دواء": 3, "drug": 2, "medicine": 3, "وصفه": 3, "prescription": 3, "صيدلي": 3, "pharmacist": 3},
    "supermarket": {"كرتونه": 2, "carton": 2, "case": 1, "pack size": 2, "عدد الحبات": 2, "وزن": 1, "weight": 1},
}
EXPIRY_HEADER = {"انتهاء", "صلاحيه", "expiry", "expiration", "exp", "best before"}

# Product / category words: share of values containing one of them.
LEXICON: dict[str, tuple[float, float, str]] = {
    "clothing": (0.25, 2, "قميص بنطلون تيشيرت جاكيت معطف فستان تنورة حذاء جزمة جوارب شال قبعة بلوزة بيجاما بدلة جينز كنزة "
                         "shirt pants trousers jacket coat dress skirt shoes sneakers socks scarf cap polo hoodie jeans "
                         "blouse sweater tshirt جاكيتات معاطف احذيه نسائي رجالي اطفال"),
    "restaurant": (0.25, 2, "وجبة برجر شاورما بيتزا ساندويش سلطة عصير قهوة كومبو مشاوي فلافل حمص مقبلات بروستد كباب مندي "
                            "meal burger pizza sandwich salad juice coffee combo grill falafel hummus shawarma kebab mezze "
                            "مقبلات مشروبات حلويات"),
    "pharmacy": (0.25, 3, "mg mcg tablet tablets capsule capsules syrup cream drops ointment injection spray gel ampoule "
                          "اقراص كبسول شراب نقط كريم مرهم حقن بخاخ امبول ملغ ادويه فيتامينات مكملات"),
    "supermarket": (0.25, 2.5, "كرتونة عبوة علبة كيس زجاجة لتر كغ غ حبة بسكويت شيبس معلبات البان منظفات تنظيف لحوم بيض خضار فواكه "
                               "مناديل ومحارم ارز سكر زيوت معكرونه حليب جبنة لبنة "
                               "pack carton pcs can bottle kg litre chips biscuit dairy detergent rice sugar oil milk cheese"),
}
_LEX = {s: (share, w, {match_key(t) for t in words.split()}) for s, (share, w, words) in LEXICON.items()}

_SIZE_VALUE = re.compile(r"(xxs|xs|s|m|l|xl|xxl|xxxl|[234]xl|\d{1,2}[-/]\d{1,2}\s?(y|yr|yrs|m|years|months)|"
                         r"free\s?size|one\s?size|موحد|فري سايز|حجم موحد)")
_ORDER_TYPES = {match_key(t) for t in ("صالة", "سفري", "توصيل", "dine in", "dine-in", "takeaway", "take away", "delivery",
                                       "drive thru", "talabat", "careem", "طلبات", "كريم", "جاهز", "pickup", "داخل المطعم")}


def _tokens(k: str) -> set[str]:
    """Words of a match_key: digits split from letters ("750مل" -> 750 مل), "ال" dropped."""
    k = re.sub(r"(\d)([^\W\d_])", r"\1 \2", k)
    return {t[2:] if t.startswith("ال") and len(t) > 4 else t for t in k.split()}


def _hkey(header) -> str:
    return " " + " ".join(t[2:] if t.startswith("ال") and len(t) > 4 else t
                          for t in match_key(str(header or "").replace("_", " ")).split()) + " "


def _header_score(headers: list[str]) -> tuple[dict[str, float], bool]:
    scores = {s: 0.0 for s in HEADER_WORDS}
    expiry = False
    for h in headers:
        hk = _hkey(h)
        for sector, words in HEADER_WORDS.items():
            for phrase in sorted(words, key=len, reverse=True):
                token = f" {phrase} "
                if token in hk:
                    scores[sector] += words[phrase]
                    hk = hk.replace(token, "  ")
        expiry = expiry or any(f" {w} " in _hkey(h) or w in _hkey(h).strip().split() for w in EXPIRY_HEADER)
    return scores, expiry


def _column(rows: list[list], i: int) -> list[str]:
    out = []
    for r in rows[:SAMPLE_ROWS]:
        v = r[i] if i < len(r) else None
        if v is None or is_null(v):
            continue
        out.append(clean_text(v))
    return out


def detect(headers: list[str], rows: list[list], prior: str | None = None) -> dict:
    """{"sector", "confidence", "scores", "signals"} from the headers and the first rows."""
    from .fields import guess_field  # fields.py does not import this module

    scores, expiry_header = _header_score(headers)
    signals: list[str] = []
    repeated = 0.0  # an "Order type" column scored for its name and again for its values
    for s, v in scores.items():
        if v:
            signals.append(f"headers:{s}")
    sample = rows[:SAMPLE_ROWS]
    kinds = {h: guess_field(h)[0] for h in headers}
    for i, h in enumerate(headers):
        vals = _column(sample, i)
        if len(vals) < 3:
            continue
        low = [to_western_digits(v).lower().strip() for v in vals]
        keys = [match_key(v) for v in vals]
        # Sizes: S M L XL, 4-5Y, one size — whatever the column is called.
        letters = sum(1 for x in low if _SIZE_VALUE.fullmatch(x))
        numeric = sum(1 for x in low if re.fullmatch(r"\d{2}", x) and 24 <= int(x) <= 60)
        if letters >= 0.3 * len(low) and letters + numeric >= 0.7 * len(low) and len(set(low)) >= 2:
            scores["clothing"] += 3 + (1 if len(set(low)) >= 5 else 0)
            signals.append(f"sizes:{h}")
        if sum(1 for k in keys if any(f" {t} " in f" {k} " for t in _ORDER_TYPES)) >= 0.6 * len(keys):
            scores["restaurant"] += 3
            signals.append(f"order_types:{h}")
            if _header_score([h])[0]["restaurant"]:
                repeated += 3
        if kinds.get(h) in ("product", "category"):
            for sector, (share, weight, words) in _LEX.items():
                hit = sum(1 for k in keys if any(w in _tokens(k) or (len(w) > 3 and w in k) for w in words))
                if hit >= share * len(keys):
                    scores[sector] += weight
                    signals.append(f"lexicon:{sector}")
    if expiry_header:
        scores["pharmacy"] += 1.5
        scores["supermarket"] += 1.5
        signals.append("expiry_column")
    if prior in scores and scores[prior] >= 1.5:
        scores[prior] += 0.75  # the shop's own industry breaks a near tie
    if prior in scores and prior != "restaurant":
        scores["restaurant"] -= repeated  # groceries deliver too: one column is one hint
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    (best, top), (_, second) = ranked[0], ranked[1]
    sector = best if top >= MIN_SCORE and top - second >= MARGIN else "general"
    # The owner said what the shop is. A customer or price list says nothing about it,
    # and one odd column does not make a grocery a restaurant.
    if prior in scores and sector != prior and (sector == "general" or top < STRONG):
        sector = prior
        signals.append(OWN_TYPE)
    confidence = round(min(0.97, top / (top + 2)), 2) if sector != "general" else round(min(0.6, top / (top + 4)), 2)
    return {"sector": sector, "confidence": confidence, "scores": {k: round(v, 2) for k, v in scores.items()}, "signals": signals}


def sector_state(headers: list[str], rows: list[list], mapping: dict | None, prior: str | None = None) -> dict:
    """The detected sector, the user's choice if any, and the one to clean with."""
    saved = (mapping or {}).get(SECTOR_KEY) or {}
    det = saved.get("detected") or detect(headers, rows, prior)
    chosen = saved.get("sector") if saved.get("sector") in SECTORS else None
    return {"detected": det["sector"], "confidence": det.get("confidence", 0), "scores": det.get("scores", {}),
            "signals": det.get("signals", []), "chosen": chosen, "sector": chosen or det["sector"],
            "labels": {k: {"en": v[0], "ar": v[1]} for k, v in LABELS.items()}}
