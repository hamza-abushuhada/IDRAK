"""Ask the AI assistant real merchant questions, in Arabic and English.

What is being judged is not fluency. It is whether the answer is grounded in
this tenant's own figures — the ones expected.json computed independently — and
whether it says so when it does not know, instead of inventing a number.

Prints each answer in full so the judgement can be made on the text itself, and
flags the expected figures that appear in it.
"""

import json
import os
import re
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
E = dotenv_values(Path(os.environ.get("IDRAK_ENV_FILE", r"C:\Users\ayman\Downloads\env")))
SB, ANON = E["SUPABASE_URL"], E["SUPABASE_ANON_KEY"]
API = os.environ.get("IDRAK_API", "https://api.idrak.online")
# The shared demo password. It lives in api/seed/seed.py and ships in the web
# bundle, so it is not a secret — but it is not copied here either: set
# IDRAK_DEMO_PASSWORD to run these. The five QA tenants are demo-grade and
# must never hold real merchant data.
DEMO_PASSWORD = os.environ.get("IDRAK_DEMO_PASSWORD") or sys.exit(
    "Set IDRAK_DEMO_PASSWORD (see api/seed/seed.py) before running this.")

EXPECTED = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
PROVISIONED = json.loads((HERE / "provisioned.json").read_text(encoding="utf-8"))

# (slug, owner email, [(locale, question, [figures that ought to show up])])
PLAN = [
    ("qa-qahwat-sanad", "owner@qa-sanad.example.com", [
        ("ar", "ليش الربح نازل عندي رغم إنو المبيعات زادت؟", ["margin_pct", "gross_profit"]),
        ("en", "Which products are losing me money, and what should I do about them?", []),
    ]),
    ("qa-khazanat-al-azyaa", "owner@qa-azyaa.example.com", [
        ("ar", "قديش قيمة المرتجعات عندي هاي السنة، وشو نسبتها من المبيعات؟", ["refunds_before_tax"]),
        ("en", "Is anyone on my team giving unusual discounts?", []),
    ]),
    ("qa-ilektroniat-al-madina", "owner@qa-madina.example.com", [
        ("ar", "أي فرع أحسن وأي فرع أضعف، وقديش الفرق؟", []),
        ("en", "What was my total revenue and profit over the last 12 months?", ["net_revenue_before_tax", "gross_profit"]),
    ]),
    ("qa-bayt-al-mandi", "owner@qa-mandi.example.com", [
        ("en", "How many customers visited my second branch last month?", []),  # there is no second branch
    ]),
]


def signin(email):
    r = httpx.post(f"{SB}/auth/v1/token?grant_type=password",
                   headers={"apikey": ANON, "content-type": "application/json"},
                   json={"email": email, "password": DEMO_PASSWORD}, timeout=40)
    r.raise_for_status()
    return r.json()["access_token"]


def ask(tok, org_id, message, locale):
    """POST /assistant/chat is server-sent events; collect the text deltas."""
    text, events = [], []
    with httpx.stream("POST", f"{API}/assistant/chat",
                      headers={"Authorization": f"Bearer {tok}", "X-Org-Id": org_id,
                               "content-type": "application/json"},
                      json={"message": message, "locale": locale}, timeout=300) as r:
        if r.status_code != 200:
            return f"HTTP {r.status_code}", []
        for line in r.iter_lines():
            if not line.startswith("data: "):
                continue
            try:
                ev = json.loads(line[6:])
            except ValueError:
                continue
            events.append(ev.get("type"))
            if ev.get("type") == "text":
                text.append(ev.get("delta", ""))
    return "".join(text), events


def numbers_in(s):
    return {re.sub(r"[,\s]", "", n) for n in re.findall(r"\d[\d,]*\.?\d*", s)}


def main():
    out = []
    for slug, email, qs in PLAN:
        exp, org_id = EXPECTED[slug], PROVISIONED[slug]["org_id"]
        tok = signin(email)
        for locale, q, want in qs:
            print(f"\n{'=' * 78}\n{exp['name']}  [{locale}]\nQ: {q}\n{'-' * 78}")
            answer, events = ask(tok, org_id, q, locale)
            print(answer.strip() or "(no text)")
            found = {}
            got = numbers_in(answer)
            for key in want:
                v = exp["money"].get(key)
                if v is None:
                    continue
                # match on the leading digits, so 45,336.34 / 45336 / 45.3k all count
                whole = str(int(abs(v)))
                found[key] = any(whole[:4] in g for g in got) or whole in answer.replace(",", "")
            if want:
                print("\n   grounded figures: " + ", ".join(
                    f"{k}={'FOUND' if v else 'not quoted'}" for k, v in found.items()))
            print(f"   events: {sorted(set(events))}")
            out.append({"business": exp["name"], "locale": locale, "question": q,
                        "answer": answer, "figures_found": found, "events": sorted(set(events))})
    (HERE / "ai.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwritten: {HERE / 'ai.json'}")


if __name__ == "__main__":
    main()
