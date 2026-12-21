"""Catalogue, inventory and permission decisions without a database or network.

Fixtures follow the official Loyverse reference response shapes (read 2026-12-21):
`GET /items` returns `{items: [{..., variants: [...]}], cursor}`, a variant carries
`variant_id`, `sku`, `barcode`, `cost`, `purchase_cost`, `default_pricing_type`,
`default_price`, `option1..3_value` and a per-store `stores[]`; `GET /inventory`
returns `{inventory_levels: [{variant_id, store_id, in_stock, updated_at}], cursor}`.
Nothing here proves a real Loyverse integration.
"""

import unittest
from decimal import Decimal

from . import loyverse, loyverse_oauth, model

STORE = "42dc2cec-6f40-11ea-bde9-1269e7c5a22d"
OTHER_STORE = "9b0f1a22-6f40-11ea-bde9-1269e7c5a22d"

DOC_ITEM = {
    "id": "497f6eca-6276-4993-bfeb-53cbbbba6f08", "handle": "t-shirt", "item_name": "T-shirt",
    "description": "", "reference_id": None, "category_id": "c1cd5bd1-6f40-11ea-bde9-1269e7c5a22d",
    "track_stock": True, "sold_by_weight": False, "is_composite": False, "use_production": False,
    "components": [], "primary_supplier_id": "dbfc5105-b3ab-4b57-a47f-d7de696f8430", "tax_ids": [],
    "modifiers_ids": [], "form": "SQUARE", "color": "GREY", "image_url": None,
    "option1_name": "Size", "option2_name": "Color", "option3_name": None,
    "created_at": "2020-03-25T19:55:23.077Z", "updated_at": "2020-03-30T08:05:10.020Z", "deleted_at": None,
    "variants": [{
        "variant_id": "8a2d415d-59aa-4132-bef3-011f97c4a0f6",
        "item_id": "497f6eca-6276-4993-bfeb-53cbbbba6f08", "sku": "10010",
        "reference_variant_id": None, "option1_value": "Large", "option2_value": "Green",
        "option3_value": None, "barcode": "6291041500213", "cost": 5, "purchase_cost": 4.5,
        "default_pricing_type": "FIXED", "default_price": 20,
        "stores": [{"store_id": STORE, "pricing_type": "FIXED", "price": 22,
                    "available_for_sale": True, "optimal_stock": None, "low_stock": None}],
        "created_at": "2020-11-04T00:00:00.000Z", "updated_at": "2020-11-05T00:00:00.000Z",
        "deleted_at": None}],
}
CATEGORIES = {"c1cd5bd1-6f40-11ea-bde9-1269e7c5a22d": "Apparel"}


def variant(**over) -> dict:
    v = dict(DOC_ITEM["variants"][0])
    v.update(over)
    return v


class CatalogueMappingTests(unittest.TestCase):
    def test_a_variant_becomes_one_product_event(self):
        ev = loyverse.map_variant(DOC_ITEM, DOC_ITEM["variants"][0], CATEGORIES, {STORE})
        self.assertEqual(ev.type, model.EVENT_PRODUCT)
        self.assertEqual(ev.external_id, "8a2d415d-59aa-4132-bef3-011f97c4a0f6",
                         "the variant id is what a receipt line carries, so both resolve alike")
        self.assertEqual(ev.version, "2020-11-05T00:00:00.000Z")
        product = ev.payload.product
        self.assertEqual((product.name, product.sku, product.barcode, product.category),
                         ("T-shirt / Large / Green", "10010", "6291041500213", "Apparel"))
        self.assertEqual((ev.payload.cost, ev.payload.price), (Decimal("5"), Decimal("22")))
        ev.validate()

    def test_a_variant_without_options_keeps_the_item_name(self):
        ev = loyverse.map_variant(DOC_ITEM, variant(option1_value=None, option2_value=None), None, None)
        self.assertEqual(ev.payload.product.name, "T-shirt")
        self.assertIsNone(ev.payload.product.category, "no category map, no invented category")

    def test_the_price_follows_the_authorized_store_then_the_default(self):
        self.assertEqual(loyverse.variant_price(DOC_ITEM["variants"][0], {STORE}), Decimal("22"))
        # A store IDRAK does not import from cannot set the price.
        other = variant(stores=[{"store_id": OTHER_STORE, "pricing_type": "FIXED", "price": 99}])
        self.assertEqual(loyverse.variant_price(other, {STORE}), Decimal("20"), "the variant default")
        self.assertEqual(loyverse.variant_price(variant(stores=[], default_price=None), {STORE}), None)
        variable = variant(stores=[{"store_id": STORE, "pricing_type": "VARIABLE", "price": None}],
                           default_pricing_type="VARIABLE", default_price=None)
        self.assertIsNone(loyverse.variant_price(variable, {STORE}),
                          "a price the POS asks for at the till is not a catalogue price")

    def test_a_deleted_item_or_variant_is_skipped_never_deleted_here(self):
        self.assertIsNone(loyverse.map_variant({**DOC_ITEM, "deleted_at": "2020-12-01T00:00:00.000Z"},
                                               DOC_ITEM["variants"][0], CATEGORIES, {STORE}))
        self.assertIsNone(loyverse.map_variant(DOC_ITEM, variant(deleted_at="2020-12-01T00:00:00.000Z"),
                                               CATEGORIES, {STORE}))

    def test_a_variant_without_an_id_is_reviewable_not_silent(self):
        with self.assertRaises(model.InvalidEvent):
            loyverse.map_variant(DOC_ITEM, variant(variant_id=None), None, None)
        with self.assertRaises(model.InvalidEvent):
            loyverse.map_variant("not an item", {}, None, None)

    def test_cost_comes_from_cost_not_purchase_cost(self):
        """`cost` is the item cost Loyverse reports; purchase_cost is a buying price."""
        ev = loyverse.map_variant(DOC_ITEM, variant(cost=7, purchase_cost=99), None, None)
        self.assertEqual(ev.payload.cost, Decimal("7"))

    def test_a_variant_with_no_cost_leaves_the_cost_alone(self):
        ev = loyverse.map_variant(DOC_ITEM, variant(cost=None), None, None)
        self.assertIsNone(ev.payload.cost, "the pipeline coalesces a null cost to the stored one")


class InventoryMappingTests(unittest.TestCase):
    LEVEL = {"variant_id": "8a2d415d-59aa-4132-bef3-011f97c4a0f6", "store_id": STORE,
             "in_stock": 9999999.999, "updated_at": "2019-08-24T14:15:22Z"}

    def test_a_balance_becomes_an_absolute_movement(self):
        ev = loyverse.map_inventory_level(self.LEVEL, {STORE: {"name": "Main store"}}, {STORE})
        self.assertEqual(ev.type, model.EVENT_INVENTORY)
        self.assertTrue(ev.payload.absolute, "in_stock is the balance, not a delta")
        self.assertEqual(ev.payload.delta, Decimal("9999999.999"))
        self.assertEqual(ev.payload.branch, "Main store")
        self.assertEqual(ev.payload.store_id, STORE)
        ev.validate()

    def test_the_identity_is_the_variant_and_store_pair(self):
        """So a replayed balance is a duplicate and a changed one an update —
        never a second adjustment."""
        ev = loyverse.map_inventory_level(self.LEVEL, {}, None)
        self.assertEqual(ev.external_id, f"8a2d415d-59aa-4132-bef3-011f97c4a0f6:{STORE}")
        same = loyverse.map_inventory_level(dict(self.LEVEL), {}, None)
        self.assertEqual(same.content_hash(), ev.content_hash())
        moved = loyverse.map_inventory_level({**self.LEVEL, "in_stock": 3}, {}, None)
        self.assertEqual(moved.external_id, ev.external_id)
        self.assertNotEqual(moved.content_hash(), ev.content_hash())

    def test_zero_stock_is_a_balance_not_a_missing_value(self):
        ev = loyverse.map_inventory_level({**self.LEVEL, "in_stock": 0}, {}, None)
        self.assertEqual(ev.payload.delta, Decimal("0"))

    def test_a_level_outside_the_authorized_stores_is_skipped(self):
        self.assertIsNone(loyverse.map_inventory_level({**self.LEVEL, "store_id": OTHER_STORE}, {}, {STORE}))

    def test_a_level_without_identity_or_balance_is_reviewable(self):
        for bad in ({**self.LEVEL, "variant_id": None}, {**self.LEVEL, "in_stock": None}):
            with self.assertRaises(model.InvalidEvent):
                loyverse.map_inventory_level(bad, {}, None)


class AttributionTests(unittest.TestCase):
    """Loyverse receipts carry `employee_id`; the name comes from /employees only."""

    def test_a_known_employee_id_attributes_the_sale(self):
        from .test_loyverse import DOC_RECEIPT, STORES
        ev = loyverse.map_receipt(dict(DOC_RECEIPT), STORES, None,
                                  {"58f53835-7a17-11ea-bde9-1269e7c5a22d": "Noor"})
        self.assertEqual(ev.payload.cashier, "Noor")

    def test_an_unknown_employee_id_leaves_the_sale_unattributed(self):
        from .test_loyverse import DOC_RECEIPT, STORES
        self.assertIsNone(loyverse.map_receipt(dict(DOC_RECEIPT), STORES, None, {"someone-else": "Noor"})
                          .payload.cashier, "the receipt carries no name to guess from")
        self.assertIsNone(loyverse.map_receipt(dict(DOC_RECEIPT), STORES).payload.cashier,
                          "no employee map at all")

    def test_an_employee_map_is_never_inferred_from_the_receipt(self):
        from .test_loyverse import DOC_RECEIPT, STORES
        ev = loyverse.map_receipt({**DOC_RECEIPT, "employee_id": None}, STORES, None, {None: "Nobody"})
        self.assertIsNone(ev.payload.cashier)


class ScopeTests(unittest.TestCase):
    def test_every_requested_scope_is_a_documented_read_permission(self):
        documented = {"CUSTOMERS_READ", "EMPLOYEES_READ", "ITEMS_READ", "INVENTORY_READ", "MERCHANT_READ",
                      "PAYMENT_TYPES_READ", "POS_DEVICES_READ", "RECEIPTS_READ", "SHIFTS_READ",
                      "STORES_READ", "SUPPLIERS_READ", "TAXES_READ"}
        self.assertTrue(set(loyverse_oauth.SCOPES) <= documented, loyverse_oauth.SCOPES)
        self.assertEqual(len(set(loyverse_oauth.SCOPES)), len(loyverse_oauth.SCOPES), "no duplicates")
        self.assertEqual(loyverse_oauth.SCOPES[:3], loyverse_oauth.CORE_SCOPES,
                         "the sales path keeps working on the original consent")

    def test_the_granted_scope_string_is_read_as_documented(self):
        self.assertEqual(loyverse_oauth.scope_set("ITEMS_READ RECEIPTS_READ"), {"ITEMS_READ", "RECEIPTS_READ"})
        self.assertEqual(loyverse_oauth.scope_set("items_read"), {"ITEMS_READ"})
        self.assertEqual(loyverse_oauth.scope_set(["ITEMS_READ"]), {"ITEMS_READ"})
        self.assertEqual(loyverse_oauth.scope_set(None), set())

    def test_an_old_consent_is_insufficient_for_the_new_capabilities(self):
        old = " ".join(loyverse_oauth.CORE_SCOPES)
        self.assertEqual(loyverse_oauth.missing_scopes(old, "sales"), ())
        self.assertEqual(loyverse_oauth.missing_scopes(old, "catalog"), ("ITEMS_READ",))
        self.assertEqual(loyverse_oauth.missing_scopes(old, "inventory"), ("INVENTORY_READ",))
        self.assertEqual(loyverse_oauth.missing_scopes(old, "employees"), ("EMPLOYEES_READ",))
        self.assertTrue(loyverse_oauth.capability_available(old, "sales"))
        self.assertFalse(loyverse_oauth.capability_available(old, "catalog"))
        self.assertEqual(loyverse_oauth.missing_scopes(old), tuple(loyverse_oauth.WIDER_SCOPES))

    def test_a_full_consent_is_sufficient_for_all_of_them(self):
        full = " ".join(loyverse_oauth.SCOPES)
        self.assertEqual(loyverse_oauth.missing_scopes(full), ())
        for capability in loyverse_oauth.CAPABILITY_SCOPES:
            self.assertTrue(loyverse_oauth.capability_available(full, capability), capability)

    def test_each_webhook_event_is_tied_to_the_permission_it_needs(self):
        self.assertEqual(set(loyverse_oauth.WEBHOOK_EVENTS),
                         {"receipts.update", "items.update", "inventory_levels.update"})
        for capability in loyverse_oauth.WEBHOOK_EVENTS.values():
            self.assertIn(capability, loyverse_oauth.CAPABILITY_SCOPES)


if __name__ == "__main__":
    unittest.main()
