const EXAMPLE = {
  id: "10482",
  number: "10482",
  created_at: "2026-01-15T14:30:00+03:00",
  status: "paid",
  payment: "cash",
  customer: { name: "Sara Ahmad", phone: "0791234567" },
  items: [{ sku: "MILK-1L", name: "Milk 1L", quantity: 2, price: 1.25 }],
  discount: 0,
  shipping: 2,
};

export const exampleOrder = JSON.stringify(EXAMPLE, null, 2);

export const storeInstructions = (address: string, key: string) => `Connect this website to Idrak

Send every order to Idrak when it is paid, cancelled or refunded.

POST ${address}/orders
Authorization: Bearer ${key}
Content-Type: application/json

${exampleOrder}

- "id" is your own order number. Send the same id again when the order changes: Idrak updates it and never counts it twice.
- "status" is paid, cancelled or refunded.
- "payment" is cash, card, cliq, wallet, online or other.
- Prices are in Jordanian dinars. "price" is for one unit, before the discount. Add "tax" only for an amount charged on top of the prices.
- Many orders in one request: {"orders": [ ... ]}, up to 100. Older orders can be sent the same way.
- Products (optional): POST ${address}/products with {"products": [{"sku": "MILK-1L", "name": "Milk 1L", "price": 1.25, "cost": 0.9, "stock": 40}]}
- To test the key: GET ${address}/ping
- A reply of 200 means Idrak has it. "problems" lists any order that needs a correction.

Keep the key on your server. Never put it in a page or an app that customers open.
`;
