// A cashier is sent no cost, supplier, profit or margin (api/app/services/cashier.py):
// those fields are missing for them, so read them only where the role may see them.
export type ProductRow = {
  id: string; sku: string | null; barcode: string | null; name: string; name_ar: string | null; brand: string | null; size: string | null;
  cost: number; price: number; tax_rate: number; reorder_level: number; is_perishable: boolean; category_id: string | null; category: string | null; category_ar: string | null;
  supplier: string | null; supplier_ar: string | null; stock: number; stock_known?: boolean; sold30: number; revenue30: number; profit30: number | null; cost_known?: boolean;
  next_expiry: string | null; margin: number | null;
  // In stock and not selling, over a month with sales on record. The server decides.
  dead?: boolean;
  // true: margin measured from this window's sales. false: the price list's
  // planned margin, because the product didn't sell (api/app/routers/workspace.py).
  margin_realised?: boolean;
};

export const daysUntil = (d: string | null) => (d ? Math.ceil((new Date(d).getTime() - Date.now()) / 86400000) : null);

// A cost more than 3x the selling price is almost always a data error (fils read
// as dinars, a carton cost on a single unit), not a real loss: show "check the
// cost" instead of a margin like -41438%.
export const SUSPECT_COST_RATIO = 3;

// The shelf price carries sales tax and the cost doesn't: take the tax out before
// comparing the two. No recorded cost means no margin, never 100%.
export const priceBeforeTax = (price: number, taxRate: number | null | undefined) => price / (1 + (taxRate || 0) / 100);
export const listMargin = (price: number, cost: number, taxRate: number | null | undefined) =>
  price > 0 && cost > 0 ? 100 - (100 * cost) / priceBeforeTax(price, taxRate) : null;

// Same rules as the "filter" in api/app/routers/workspace.py (products).
export function productFlags(p: ProductRow) {
  const exp = daysUntil(p.next_expiry);
  const belowCost = p.price > 0 && p.cost > priceBeforeTax(p.price, p.tax_rate);
  return {
    // A product with no selling price (a raw material) isn't sold below cost.
    belowCost,
    suspectCost: belowCost && p.cost > p.price * SUSPECT_COST_RATIO,
    // No stock record at all means stock isn't tracked, not that it's out.
    lowStock: p.stock_known !== false && p.stock <= p.reorder_level,
    dead: !!p.dead,
    expiring: exp !== null && exp <= 14,
    expDays: exp,
  };
}

