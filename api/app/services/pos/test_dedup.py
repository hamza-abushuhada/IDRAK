"""Cross-source sale fingerprints (T4.1) — pure, no database.

The whole point of these tests is the direction the logic fails in. A wrong
fingerprint hides a real sale, so every case here that is short of proof must
produce **no** fingerprint, and the suite says so case by case rather than
asserting that the happy path works.
"""

import datetime as dt
import unittest
from decimal import Decimal

from app.services.pos import dedup, model

WHEN = dt.datetime(2026, 5, 4, 12, 0, tzinfo=dt.timezone.utc)


def line(sku='SOAP-1', qty='2', price='9.000', barcode=None, name='Olive soap'):
    return model.SaleLine(product=model.ProductRef(name=name, sku=sku, barcode=barcode),
                          quantity=Decimal(qty), unit_price=Decimal(price))


def sale(**over) -> model.Sale:
    base = dict(external_id='w-1', invoice_number='727', occurred_at=WHEN,
                lines=[line()], customer_phone='0790000000', customer_email='dana@example.com')
    return model.Sale(**{**base, **over})


class PolicyTests(unittest.TestCase):
    def test_deduplication_is_off_until_the_owner_says_the_systems_share_orders(self):
        self.assertFalse(dedup.enabled(None))
        self.assertFalse(dedup.enabled({}))
        self.assertFalse(dedup.enabled({'shares_orders': False}))
        self.assertFalse(dedup.enabled({'shares_orders': 'yes'}))   # only a real true counts
        self.assertTrue(dedup.enabled({'shares_orders': True}))


class CrossReferenceTests(unittest.TestCase):
    def test_a_cross_reference_is_only_read_from_a_field_the_owner_named(self):
        self.assertEqual(dedup.cross_reference(sale(), None), '')
        self.assertEqual(dedup.cross_reference(sale(), {}), '')
        self.assertEqual(dedup.cross_reference(sale(), {'order_ref_field': 'invoice_number'}), '727')

    def test_a_field_nobody_approved_is_never_read(self):
        self.assertEqual(dedup.cross_reference(sale(), {'order_ref_field': 'external_id'}), '')
        self.assertEqual(dedup.cross_reference(sale(), {'order_ref_field': 'cashier'}), '')

    def test_a_cross_reference_too_short_to_mean_anything_is_refused(self):
        self.assertEqual(
            dedup.cross_reference(sale(invoice_number='7'), {'order_ref_field': 'invoice_number'}), '')

    def test_a_shared_order_number_is_identity_on_its_own(self):
        cfg = {'shares_orders': True, 'order_ref_field': 'invoice_number'}
        a = dedup.fingerprints(sale(external_id='woo-727'), cfg)
        b = dedup.fingerprints(sale(external_id='loy-999', customer_email=None,
                                    customer_phone=None, lines=[line(sku=None)]), cfg)
        self.assertEqual(a[0][1], dedup.STRONG_CROSS_REF)
        self.assertEqual(a[0][0], b[0][0])      # the same order, whatever else differs


class ExactMatchTests(unittest.TestCase):
    def test_the_same_sale_from_two_systems_shares_a_fingerprint(self):
        woo = dedup.fingerprints(sale(external_id='woo-727', invoice_number='727'))
        till = dedup.fingerprints(sale(external_id='loy-5', invoice_number='R-5'))
        self.assertTrue(set(f for f, _, _ in woo) & set(f for f, _, _ in till))

    def test_a_few_minutes_apart_is_still_the_same_sale(self):
        later = sale(external_id='loy-5', occurred_at=WHEN + dt.timedelta(minutes=12))
        self.assertTrue(set(f for f, _, _ in dedup.fingerprints(sale()))
                        & set(f for f, _, _ in dedup.fingerprints(later)))

    def test_an_hour_apart_is_two_sales(self):
        later = sale(external_id='loy-5', occurred_at=WHEN + dt.timedelta(hours=1))
        self.assertFalse(set(f for f, _, _ in dedup.fingerprints(sale()))
                         & set(f for f, _, _ in dedup.fingerprints(later)))

    def test_the_same_total_with_different_items_is_not_the_same_sale(self):
        other = sale(external_id='loy-5', lines=[line(sku='ZA-250', qty='1', price='18.000')])
        self.assertEqual(sale().total(), other.total())
        self.assertFalse(set(f for f, _, _ in dedup.fingerprints(sale()))
                         & set(f for f, _, _ in dedup.fingerprints(other)))

    def test_the_same_items_at_a_different_total_is_not_the_same_sale(self):
        other = sale(external_id='loy-5', discount=Decimal('1.000'))
        self.assertFalse(set(f for f, _, _ in dedup.fingerprints(sale()))
                         & set(f for f, _, _ in dedup.fingerprints(other)))

    def test_a_different_quantity_of_the_same_item_is_not_the_same_sale(self):
        other = sale(external_id='loy-5', lines=[line(qty='3')])
        self.assertFalse(set(f for f, _, _ in dedup.fingerprints(sale()))
                         & set(f for f, _, _ in dedup.fingerprints(other)))

    def test_a_different_customer_is_not_the_same_sale(self):
        other = sale(external_id='loy-5', customer_email='other@example.com')
        self.assertFalse(set(f for f, _, _ in dedup.fingerprints(sale()))
                         & set(f for f, _, _ in dedup.fingerprints(other)))

    def test_the_same_phone_written_two_ways_is_one_customer(self):
        other = sale(external_id='loy-5', customer_email=None, customer_phone='+962 79 000 0000')
        mine = sale(customer_email=None, customer_phone='0790000000')
        self.assertTrue(set(f for f, _, _ in dedup.fingerprints(mine))
                        & set(f for f, _, _ in dedup.fingerprints(other)))


class NotEnoughEvidenceTests(unittest.TestCase):
    """Every way a sale can fail to be identifiable. All must produce nothing."""

    def test_a_walk_in_with_no_contact_is_never_matched(self):
        self.assertEqual(dedup.fingerprints(sale(customer_phone=None, customer_email=None)), [])

    def test_a_line_without_a_sku_or_barcode_disqualifies_the_whole_sale(self):
        self.assertEqual(dedup.fingerprints(sale(lines=[line(sku=None)])), [])
        self.assertEqual(dedup.fingerprints(sale(lines=[line(), line(sku=None, name='Other')])), [])

    def test_a_barcode_will_do_where_there_is_no_sku(self):
        s = sale(lines=[line(sku=None, barcode='6291000000011')])
        self.assertTrue(dedup.fingerprints(s))

    def test_a_sale_with_no_lines_is_never_matched(self):
        self.assertEqual(dedup.fingerprints(sale(lines=[])), [])

    def test_names_are_never_a_matching_key(self):
        """Two different products that happen to share a name must not collide."""
        a = sale(lines=[line(sku='A-1', name='Olive soap')])
        b = sale(external_id='loy-5', lines=[line(sku='B-2', name='Olive soap')])
        self.assertFalse(set(f for f, _, _ in dedup.fingerprints(a))
                         & set(f for f, _, _ in dedup.fingerprints(b)))


class NearMatchTests(unittest.TestCase):
    def test_the_same_money_at_the_same_moment_shares_a_near_key(self):
        other = sale(external_id='loy-5', lines=[line(sku='ZA-250', qty='1', price='18.000')],
                     customer_phone=None, customer_email=None)
        self.assertTrue(set(dedup.near_fingerprints(sale())) & set(dedup.near_fingerprints(other)))

    def test_a_near_key_is_not_a_fingerprint(self):
        """It cannot be mistaken for identity: the two namespaces never meet."""
        strong = {f for f, _, _ in dedup.fingerprints(sale())}
        self.assertFalse(strong & set(dedup.near_fingerprints(sale())))
        self.assertTrue(all(f.startswith(dedup.NEAR_MATCH) for f in dedup.near_fingerprints(sale())))

    def test_a_different_total_is_not_even_a_near_match(self):
        other = sale(external_id='loy-5', discount=Decimal('1.000'))
        self.assertFalse(set(dedup.near_fingerprints(sale())) & set(dedup.near_fingerprints(other)))


class CostKnownTests(unittest.TestCase):
    """The approved cost policy, at the level of the canonical model."""

    def test_a_line_states_a_known_cost_by_default(self):
        self.assertTrue(line().cost_known)

    def test_an_unknown_cost_is_not_part_of_the_content_fingerprint(self):
        """So marking a cost unknown cannot make an already-imported sale look
        changed, and no existing row is rewritten by this policy."""
        known = sale()
        unknown = sale(lines=[model.SaleLine(product=model.ProductRef(name='Olive soap', sku='SOAP-1'),
                                             quantity=Decimal('2'), unit_price=Decimal('9.000'),
                                             cost_known=False)])
        a = model.Event(type=model.EVENT_SALE, external_id='w-1', occurred_at=WHEN, payload=known)
        b = model.Event(type=model.EVENT_SALE, external_id='w-1', occurred_at=WHEN, payload=unknown)
        self.assertEqual(a.content_hash(), b.content_hash())
