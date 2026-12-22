"""Ask IDRAK what each QA business looks like, and hold it against expected.json.

Signs in as each business's own owner on production, calls the endpoints the
screens call, and compares every figure to the independently computed ones in
expected.json. Also checks that an owner cannot read another tenant by asking
for it, and that internal totals agree with each other.

Writes compare.json (verdicts) and compare_raw.json (what the API actually said).
"""

import json
import os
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
OWNERS = {
    "qa-qahwat-sanad": "owner@qa-sanad.example.com",
    "qa-sooq-al-rawdah": "owner@qa-rawdah.example.com",
    "qa-khazanat-al-azyaa": "owner@qa-azyaa.example.com",
    "qa-bayt-al-mandi": "owner@qa-mandi.example.com",
    "qa-ilektroniat-al-madina": "owner@qa-madina.example.com",
}
START, END = "2025-12-21", "2026-12-21"
results = []


def check(business, what, expected, actual, tol=0.005, note=""):
    if expected is None and actual is None:
        ok, detail = True, "both unavailable"
    elif expected is None or actual is None:
        ok, detail = False, f"expected {expected!r}, got {actual!r}"
    else:
        try:
            e, a = float(expected), float(actual)
            diff = abs(e - a)
            ok = diff <= max(abs(e) * tol, 0.011)
            detail = f"expected {e:,.2f}, got {a:,.2f}" + (f"  OFF BY {diff:,.2f}" if not ok else "")
        except (TypeError, ValueError):
            ok = expected == actual
            detail = f"expected {expected!r}, got {actual!r}"
    results.append({"business": business, "check": what, "pass": ok, "detail": detail, "note": note})
    print(f"   [{'PASS' if ok else 'FAIL'}] {what:44} {detail}{('  — ' + note) if note else ''}")
    return ok


def signin(email):
    r = httpx.post(f"{SB}/auth/v1/token?grant_type=password",
                   headers={"apikey": ANON, "content-type": "application/json"},
                   json={"email": email, "password": DEMO_PASSWORD}, timeout=40)
    r.raise_for_status()
    return r.json()["access_token"]


def get(tok, org_id, path, **params):
    r = httpx.get(f"{API}{path}", headers={"Authorization": f"Bearer {tok}", "X-Org-Id": org_id},
                  params=params, timeout=240)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r.text


def main():
    raw = {}
    for slug, email in OWNERS.items():
        exp, prov = EXPECTED[slug], PROVISIONED[slug]
        org_id, name, m = prov["org_id"], exp["name"], exp["money"]
        print(f"\n=== {name} ===")
        tok = signin(email)
        raw[slug] = {}

        # ---- tenant isolation ---------------------------------------------
        other = next(v["org_id"] for k, v in PROVISIONED.items() if k != slug)
        code, _ = get(tok, other, "/insights/dashboard", start=START, end=END)
        check(name, "another tenant's org_id is refused", "refused",
              "refused" if code in (401, 403, 404) else f"allowed (HTTP {code})",
              note=f"asked for {other[:8]}…")

        # ---- dashboard money ------------------------------------------------
        code, dash = get(tok, org_id, "/insights/dashboard", start=START, end=END)
        raw[slug]["dashboard"] = dash
        if code != 200:
            check(name, "dashboard responds", 200, code)
            continue
        k = dash["kpis"]
        check(name, "revenue (net of returns, before tax)", m["net_revenue_before_tax"], k.get("revenue"))
        check(name, "gross sales before returns", m["gross_sales_before_tax"], k.get("gross_sales"))
        check(name, "returns value", m["refunds_before_tax"], k.get("returns_value"))
        check(name, "gross profit", m["gross_profit"], k.get("profit"))
        check(name, "margin %", m["margin_pct"], k.get("margin"), tol=0.01)
        check(name, "discounts", m["discounts_on_completed"], k.get("discounts"))
        check(name, "completed transactions", exp["documents"].get("completed"), k.get("tx"))
        check(name, "returns (document count)", exp["documents"].get("returned", 0), k.get("returns"))
        check(name, "voids (document count)", exp["documents"].get("void", 0), k.get("voids"))
        check(name, "every sold line has a cost", 0, k.get("lines_without_cost"))
        check(name, "cost coverage %", 100.0, k.get("cost_coverage_pct"))

        # ---- internal consistency -------------------------------------------
        check(name, "daily series sums to revenue", k.get("revenue"),
              sum(s["revenue"] for s in dash.get("series", [])), tol=0.001)
        check(name, "branch revenue sums to revenue", k.get("revenue"),
              sum(b["revenue"] for b in dash.get("branches", [])), tol=0.001)
        check(name, "category revenue sums to revenue", k.get("revenue"),
              sum(c["revenue"] for c in dash.get("categories", [])), tol=0.001)
        check(name, "payment revenue sums to revenue", k.get("revenue"),
              sum(p["revenue"] for p in dash.get("payments", [])), tol=0.002,
              note="payments are recorded on completed sales only")

        # ---- per branch, against the independent figures ----------------------
        got = {b["name"]: b for b in dash.get("branches", [])}
        for b in exp["branches"]:
            if b["branch"] in got:
                check(name, f"branch revenue — {b['branch']}", b["revenue"], got[b["branch"]]["revenue"])

        # ---- the other screens respond ---------------------------------------
        for label, path, params in (("money leaks", "/insights/leaks", {"start": START, "end": END}),
                                    ("forecast", "/insights/forecast", {}),
                                    ("reorder planner", "/insights/reorder", {}),
                                    ("basket analysis", "/insights/basket", {}),
                                    ("customers", "/insights/customers", {}),
                                    ("goals", "/goals", {}),
                                    ("alerts", "/alerts", {}),
                                    ("compliance", "/compliance", {}),
                                    ("report catalogue", "/reports/catalog", {}),
                                    ("reports summary", "/reports/summary", {"start": START, "end": END})):
            code, body = get(tok, org_id, path, **params)
            raw[slug][label] = body
            check(name, f"{label} responds", 200, code)

    (HERE / "compare_raw.json").write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    (HERE / "compare.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    bad = [r for r in results if not r["pass"]]
    print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
    for r in bad:
        print(f"   FAIL  {r['business'][:34]:34} {r['check']}: {r['detail']}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
