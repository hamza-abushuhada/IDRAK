# 05 — Product recommendations

Based on a full pass over semifinal after importing 24,000 invoices, 76,818 sale lines, 950
returns and 4,100 purchase invoices. These are product observations, **not** instructions to
change code now.

## 1. What is genuinely good — protect it

The import pipeline is the strongest part of the product, and it is better than most of what it
competes with:

- **Ten files, 112,000+ rows, zero rows lost.** Every count matched an independent computation
  exactly. That is rare and it is the product's real moat.
- **Arabic values under English headers mapped with no correction**, BOM included.
- **It refused to guess on purchases.** `12_purchases.csv` was detected as Supplier purchases and
  the Clean button stayed *disabled* until the user confirmed the type. This is exactly the
  failure the dataset was built to provoke, and IDRAK passed it.
- **Returns were classified correctly** from negative quantities and quantified to the fil.
- **The analytics that matter found what was planted**: the right over-discounting cashier, the
  right 3 loss-making products, both deliberately-seeded product pairs, the right 96 lapsed
  customers, the right dead-stock count.
- **Goals and Alerts both compute correctly** against real data.

The analysis engine is sound. The problems are in the money model and in consistency, not in the
core of the product.

## 2. The one thing to fix before anyone else sees this

**Money Leaks' "missing stock" must not ship as it stands.** Telling an owner they are losing
JD 1,001,944 a year — more than double their lifetime sales — and pointing at staff theft is not
a rough estimate, it is a credibility-ending number. It is also the first thing on the Reports
page.

The underlying idea (counted stock vs received − sold) is good. It needs:

- an **opening balance** and a **"stock counted as of" date** per item/branch, so historical
  purchases before that date aren't treated as still on the shelf;
- a **sanity ceiling** — no leak finding should ever be allowed to exceed, say, a few percent of
  revenue for the same period without being downgraded to "your stock data looks incomplete";
- different copy when the cause is more likely missing data than theft. Accusing staff should be
  the last explanation offered, not the first.

Until the opening-balance concept exists, this finding would be better **hidden** than shown.

## 3. Settle on one definition of money, then one of time

Right now the product answers "what is my profit?" with at least three different numbers
depending on where you look, and "what did I sell in the last 30 days?" with four.

- **One profit formula, one cost basis.** Decide that cost of goods = the cost on the sale line
  (which the data already carries), and use it in the invoice drawer, product margins, dashboard
  and reports alike. Today the drawer ignores discounts, product margin uses catalogue cost, and
  the aggregate uses something that matches neither.
- **One "today" and one window.** Anchor every page to the same clock and the same 30-day
  boundary. If the data ends before today, say so once ("your data ends 16 Dec") rather than
  letting each page silently choose its own anchor.

This is worth more than any new feature. A merchant who sees two numbers for the same question
stops trusting both.

## 4. Tax is a missing feature, not just a bug

Tax arrived in the file, was mapped, and vanished. Beyond fixing the drop, tax deserves to be
first-class: a tax total on the dashboard, a tax column in Reports, and tax per invoice — because
the product already markets e-invoice readiness. And the readiness checklist should never mark a
check "Done" for a field that holds no data; "No tax data found" is the honest state.

## 5. Customers + Customer insights — confirmed duplicate, merge them

The earlier product decision (**KEEP + MERGE**) is correct and this run confirms it with evidence:
both pages show the **same five segments, the same counts (377 / 385 / 344 / 48 / 96) and the
same spend figures**. Customer insights adds only the "Regulars you're about to lose" table with
a *Win back* action; Customers adds only the sortable list.

The merge is straightforward: one page, segment cards across the top, the customer list below
filtered by the selected segment, and the win-back action on the row. Two sidebar entries for one
dataset is a cost with no benefit.

While merging, fix the segment rules shown on the page: the printed definitions
("8+ visits or 150+ JD in 90 days" for Champions, "4+ visits in the last 90 days" for Loyal) do
**not** reproduce the counts shown (I get 54 and 449 against the displayed 48 and 377). Either the
rules or the labels are wrong, and a merchant acting on "Champions" deserves to know which.

## 6. The cleaning UI should show what it decided, not just what it doubts

Two moments where the UI undersells correct work:

- The returns file kept warning *"Idrak won't guess these"* on the same screen where it reported
  *"950 return invoices imported as returns"*. It did guess, correctly. The warning should resolve
  into a confirmation once the import classifies the rows.
- "436 products updated" against a 240-product catalogue made a perfectly clean import look
  broken. Count the thing you name.

Related, and still open from the earlier session: the **rejected-merge state needs to persist
visibly** across tab navigation. It could not be re-tested here because no merges were proposed on
any of the ten files — worth a targeted test with a deliberately messy file.

## 7. Smaller things worth doing

- **Product detail page.** Invoices open a drawer; products do not open at all. One product's
  history — sales trend, cost changes, branch split, returns, who buys it — is the natural next
  click from Products and from Best sellers, and it is where the cost-change story (19 SKUs here)
  would become visible to the owner.
- **Low stock filter** should reuse whatever Alerts and the Reorder planner use; they both get it
  right.
- **Business-type detection** should not fall to "couldn't tell" on files identical to ones it
  just classified at 74 %. Remembering the org's confirmed type across uploads would fix it.
- **Products page is locked to "last 30 days"** with no date control while every neighbouring page
  has one.
- **Branch city is blank** for all four branches, and Settings offers the list — a one-time prompt
  after import would close the gap that costs the E-invoice score.
- Dead stock is correct but **shows JD 0 tied-up value** on the Money leaks page; 20 dead items
  must be worth something.

## 8. What the dataset could not test — and what that means for release

CSV import cannot exercise **Idrak AI**, **IDRAK Connect**, **outbound email/WhatsApp**, or
**billing and team roles**. None of these should be called working or broken on the strength of
this run. Before release they need their own passes — in particular the three outbound actions I
deliberately did not trigger (weekly digest email, PO-by-email, email alerts), since those send
real messages to real people and are the easiest place to do visible damage.
