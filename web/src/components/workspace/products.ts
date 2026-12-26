export type ProductRow = {
  id: string; sku: string | null; barcode: string | null; name: string; name_ar: string | null; brand: string | null; size: string | null;
  cost: number; price: number; tax_rate: number; reorder_level: number; is_perishable: boolean; category_id: string | null; category: string | null; category_ar: string | null;
  supplier: string | null; supplier_ar: string | null; stock: number; stock_known?: boolean; sold30: number; revenue30: number; profit30: number | null; cost_known?: boolean;
  next_expiry: string | null; margin: number | null;
  dead?: boolean;
  margin_realised?: boolean;
};

export const daysUntil = (d: string | null) => (d ? Math.ceil((new Date(d).getTime() - Date.now()) / 86400000) : null);

const SUSPECT_COST_RATIO = 3;

export const priceBeforeTax = (price: number, taxRate: number | null | undefined) => price / (1 + (taxRate || 0) / 100);
export const listMargin = (price: number, cost: number, taxRate: number | null | undefined) =>
  price > 0 && cost > 0 ? 100 - (100 * cost) / priceBeforeTax(price, taxRate) : null;

export function productFlags(p: ProductRow) {
  const exp = daysUntil(p.next_expiry);
  const belowCost = p.price > 0 && p.cost > priceBeforeTax(p.price, p.tax_rate);
  return {
    belowCost,
    suspectCost: belowCost && p.cost > p.price * SUSPECT_COST_RATIO,
    lowStock: p.stock_known !== false && p.stock <= p.reorder_level,
    dead: !!p.dead,
    expiring: exp !== null && exp <= 14,
    expDays: exp,
  };
}
