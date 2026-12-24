"""The four connection states and the coverage derivation (T5.2).

Every case here is about not lying to a merchant. A link that cannot read stock
must not show empty shelves; a store that keeps no cost of goods must not look
like pure margin; a connection that only polls must not be dressed up as
near-real-time; and nothing, anywhere, may be rendered as a percentage of a sync
nobody can measure.
"""

import datetime as dt
import unittest

from app.services.pos import coverage

NOW = dt.datetime(2026, 6, 15, 12, tzinfo=dt.timezone.utc)


def conn(**over) -> dict:
    base = {'provider_code': 'loyverse', 'status': 'connected', 'last_error': None,
            'last_success_at': NOW - dt.timedelta(minutes=5), 'config': {'auto_sync': True}}
    return {**base, **over}


def caps(**over) -> dict:
    granted = {'sales': True, 'catalog': True, 'inventory': True, 'employees': True, **over}
    return {'capabilities': granted, 'needs_reconsent': not all(granted.values())}


class StateTests(unittest.TestCase):
    def test_a_working_link_that_succeeded_recently_is_connected(self):
        self.assertEqual(coverage.state(conn(), now=NOW), coverage.CONNECTED)

    def test_a_leased_job_is_syncing(self):
        self.assertEqual(coverage.state(conn(), running=True, now=NOW), coverage.SYNCING)

    def test_a_quiet_link_becomes_delayed_rather_than_staying_green(self):
        old = conn(last_success_at=NOW - dt.timedelta(hours=coverage.FRESHNESS_HOURS + 1))
        self.assertEqual(coverage.state(old, now=NOW), coverage.DELAYED)

    def test_a_weekend_of_silence_is_not_called_a_problem(self):
        quiet = conn(last_success_at=NOW - dt.timedelta(hours=coverage.FRESHNESS_HOURS - 1))
        self.assertEqual(coverage.state(quiet, now=NOW), coverage.CONNECTED)

    def test_records_waiting_for_an_answer_are_not_a_late_sync(self):
        """The shop's connection works; three of its records need a decision. Saying
        "update delayed" sent the owner to look for a fault that did not exist."""
        self.assertEqual(coverage.state(conn(), open_errors=3, now=NOW), coverage.REVIEW)
        self.assertEqual(coverage.state(conn(last_error='source_unreachable'), open_errors=3, now=NOW),
                         coverage.DELAYED, 'a stopped sync is still the more urgent news')

    def test_a_revoked_consent_asks_for_reconnection_not_patience(self):
        self.assertEqual(coverage.state(conn(last_error='reconnect_required'), now=NOW),
                         coverage.RECONNECT)

    def test_a_missing_permission_is_a_reconnection_because_waiting_cannot_grant_it(self):
        self.assertEqual(coverage.state(conn(), permissions=caps(inventory=False), now=NOW),
                         coverage.RECONNECT)

    def test_reconnection_outranks_everything_else_a_merchant_could_be_told(self):
        """Only one thing can be the next action, so it must be the real one."""
        both = conn(last_error='reconnect_required')
        self.assertEqual(coverage.state(both, running=True, open_errors=9, now=NOW),
                         coverage.RECONNECT)

    def test_a_disconnected_link_says_so_and_nothing_else(self):
        self.assertEqual(coverage.state(conn(status='disconnected', last_error='reconnect_required'),
                                        now=NOW), coverage.DISCONNECTED)

    def test_a_link_that_has_never_succeeded_is_never_reported_as_up_to_date(self):
        for status in ('connected', 'error', 'paused', 'pending'):
            with self.subTest(status):
                self.assertNotEqual(coverage.state(conn(status=status, last_success_at=None),
                                                   now=NOW), coverage.CONNECTED)

    def test_a_naive_timestamp_is_read_as_utc_rather_than_crashing(self):
        naive = conn(last_success_at=dt.datetime(2026, 6, 15, 11, 55))
        self.assertEqual(coverage.state(naive, now=NOW), coverage.CONNECTED)


class CoverageTests(unittest.TestCase):
    def test_loyverse_covers_exactly_what_its_consent_granted(self):
        full = coverage.data_coverage(conn(), caps())
        self.assertEqual(full['inventory'], coverage.YES)
        self.assertEqual(full['cost'], coverage.YES)
        self.assertEqual(full['employees'], coverage.YES)

    def test_a_consent_without_stock_shows_stock_unavailable_never_zero(self):
        thin = coverage.data_coverage(conn(), caps(inventory=False))
        self.assertEqual(thin['inventory'], coverage.NO)
        self.assertIn('inventory', coverage.summary(conn(), permissions=caps(inventory=False),
                                                    now=NOW)['unavailable'])

    def test_without_the_items_scope_loyverse_states_no_cost_either(self):
        """The cost lives on the item, so no items means no cost — not a zero cost."""
        self.assertEqual(coverage.data_coverage(conn(), caps(catalog=False))['cost'], coverage.NO)

    def test_woocommerce_keeps_a_cost_only_where_the_merchant_turned_it_on(self):
        cov = coverage.data_coverage(conn(provider_code='woocommerce'))
        self.assertEqual(cov['cost'], coverage.PARTIAL)
        self.assertEqual(cov['sales'], coverage.YES)

    def test_woocommerce_stock_is_partial_because_only_some_products_are_tracked(self):
        cov = coverage.data_coverage(conn(provider_code='woocommerce'))
        self.assertEqual(cov['inventory'], coverage.PARTIAL)

    def test_neither_platform_claims_to_provide_expenses(self):
        for code in ('loyverse', 'woocommerce'):
            with self.subTest(code):
                self.assertEqual(coverage.data_coverage(conn(provider_code=code), caps())['expenses'],
                                 coverage.NO)

    def test_every_kind_is_answered_for_every_supported_platform(self):
        """A missing key would let a screen fall back to a zero by accident."""
        for code in ('loyverse', 'woocommerce', 'lab_pos', 'demo'):
            with self.subTest(code):
                cov = coverage.data_coverage(conn(provider_code=code), caps())
                self.assertEqual(set(cov), set(coverage.KINDS))
                self.assertTrue(all(v in (coverage.YES, coverage.PARTIAL, coverage.NO)
                                    for v in cov.values()))


class UpdatesTests(unittest.TestCase):
    def test_a_registered_webhook_is_reported_as_arriving_on_its_own(self):
        self.assertEqual(coverage.updates_by(conn(config={'webhooks': {'receipts.update': 'w1'}})),
                         'webhook')

    def test_a_woocommerce_store_with_no_secret_is_polling_not_real_time(self):
        """A read key cannot create a hook, so claiming near-real-time would have a
        merchant waiting for updates that were never going to arrive."""
        self.assertEqual(coverage.updates_by(conn(provider_code='woocommerce',
                                                  config={'auto_sync': True})), 'polling')

    def test_a_store_that_gave_us_its_own_secret_really_is_real_time(self):
        self.assertEqual(coverage.updates_by(conn(provider_code='woocommerce',
                                                  config={'auto_sync': True}),
                                             webhook_secret=True), 'webhook')

    def test_without_automatic_sync_the_answer_is_manual(self):
        self.assertEqual(coverage.updates_by(conn(config={})), 'manual')

    def test_a_disconnected_link_promises_no_updates_at_all(self):
        self.assertEqual(coverage.updates_by(conn(status='disconnected',
                                                  config={'webhooks': {'a': 'b'}})), 'manual')


class SummaryTests(unittest.TestCase):
    def test_the_summary_carries_no_progress_figure_of_any_kind(self):
        text = str(coverage.summary(conn(), permissions=caps(), now=NOW))
        for forbidden in ('percent', 'progress', 'eta', '%'):
            self.assertNotIn(forbidden, text.lower())

    def test_the_only_time_shown_is_the_one_that_really_happened(self):
        s = coverage.summary(conn(), permissions=caps(), now=NOW)
        self.assertEqual(s['last_success_at'], conn()['last_success_at'])
        self.assertEqual(set(s), {'state', 'coverage', 'unavailable', 'partial', 'updates_by', 'instant_updates',
                                  'last_success_at', 'sync', 'needs_reconsent'})

    def test_the_summary_can_carry_no_credential(self):
        secretive = conn(config={'auto_sync': True, 'access_token': 'should-never-appear',
                                 'webhook_secret': 'nor-this'})
        self.assertNotIn('should-never-appear', str(coverage.summary(secretive, now=NOW)))
        self.assertNotIn('nor-this', str(coverage.summary(secretive, now=NOW)))

    def test_instant_updates_say_what_is_true_of_the_store(self):
        def of(**cfg):
            return coverage.summary(conn(provider_code='woocommerce', config={'auto_sync': True, **cfg}), now=NOW)
        # Connected before there was a choice: reading only, on the schedule.
        self.assertEqual((of()['instant_updates'], of()['updates_by']), ('off', 'polling'))
        approved = {'key_scope': 'read_write', 'autosync': 'webhook'}
        self.assertEqual((of(**approved)['instant_updates'], of(**approved)['updates_by']), ('setting_up', 'polling'))
        on = {**approved, 'webhooks': ['order.created', 'order.updated'], 'webhooks_checked': True}
        self.assertEqual((of(**on)['instant_updates'], of(**on)['updates_by']), ('on', 'webhook'))
        refused = {**approved, 'webhooks_checked': True}
        self.assertEqual((of(**refused)['instant_updates'], of(**refused)['updates_by']), ('problem', 'polling'))
        self.assertIsNone(coverage.summary(conn(), permissions=caps(), now=NOW)['instant_updates'])

    def test_a_woocommerce_summary_names_cost_and_stock_as_partial(self):
        s = coverage.summary(conn(provider_code='woocommerce'), now=NOW)
        self.assertIn('cost', s['partial'])
        self.assertNotIn('cost', s['unavailable'])
        self.assertIn('inventory', s['partial'])
        self.assertNotIn('inventory', s['unavailable'])


class WhatARealShopFound(unittest.TestCase):
    """Two things a live Loyverse merchant exposed that no fixture had.

    Both were failures of honesty in the merchant's own direction: the screen
    understated what the link could do. A merchant who grants ten scopes and is
    told that products, stock, cost and staff are unavailable has been given a
    reason to reconnect that does not exist; one whose receipts arrive by signed
    webhook and is told "polling" will not trust the figures they see.
    """

    def test_a_connection_with_live_webhooks_is_not_called_polling(self):
        # The subscription is recorded on the connection; the ids stay with the
        # credentials, where coverage can never see them.
        subscribed = conn(config={'auto_sync': True,
                                  'webhooks': ['inventory_levels.update', 'items.update', 'receipts.update']})
        self.assertEqual(coverage.updates_by(subscribed), 'webhook')
        self.assertEqual(coverage.summary(subscribed, permissions=caps(), now=NOW)['updates_by'], 'webhook')

    def test_without_a_recorded_subscription_polling_is_still_the_honest_answer(self):
        self.assertEqual(coverage.updates_by(conn()), 'polling')

    def test_full_consent_is_never_reported_as_nothing_but_sales(self):
        """The list endpoint omitted `permissions`, so every capability defaulted
        to false and the integrations screen contradicted the detail view of the
        same connection. Coverage must be derived wherever it is shown."""
        granted = coverage.data_coverage(conn(), caps())
        self.assertEqual({k: v for k, v in granted.items() if k != 'expenses'},
                         {'sales': 'yes', 'catalog': 'yes', 'inventory': 'yes',
                          'cost': 'yes', 'customers': 'yes', 'employees': 'yes'})
        # And the fallback, when nothing is known, must not claim coverage either.
        self.assertEqual(coverage.data_coverage(conn(), None)['catalog'], 'no')


def job(**over) -> dict:
    """The newest sales job of a connection, as the router selects it."""
    base = {'state': 'success', 'error': None, 'attempts': 0, 'at': NOW - dt.timedelta(minutes=5)}
    return {**base, **over}


class SyncHealthTests(unittest.TestCase):
    """Four honest kinds, and the line between "late" and "stopped".

    Production taught this one: a store went off the air, its job spent all
    eight attempts and died, and the screen kept a green tick for seven hours
    because the failure lived only on the job row. The opposite error is just as
    bad -- telling a shop to reconnect when a cable is out -- so the cases below
    pin both directions.
    """

    def test_a_link_that_is_working_is_simply_ok(self):
        self.assertEqual(coverage.sync_health(conn(), job())['health'], coverage.SYNC_OK)

    def test_a_failure_with_attempts_left_is_retrying_not_stopped(self):
        h = coverage.sync_health(conn(), job(state='queued', error='worker_error', attempts=3))
        self.assertEqual(h['health'], coverage.SYNC_RETRYING)
        self.assertEqual(h['attempts'], 3)

    def test_a_spent_retry_budget_is_stopped(self):
        h = coverage.sync_health(conn(), job(state='failed', error='worker_error', attempts=8))
        self.assertEqual(h['health'], coverage.SYNC_STOPPED)

    def test_the_connection_column_alone_still_says_stopped(self):
        """The job row may age out; the durable record must still speak."""
        h = coverage.sync_health(conn(last_error=coverage.SOURCE_UNREACHABLE))
        self.assertEqual(h['health'], coverage.SYNC_STOPPED)
        self.assertEqual(h['reason'], coverage.SOURCE_UNREACHABLE)

    def test_an_unreachable_store_is_never_asked_to_reconnect(self):
        """No OAuth round-trip cures a network outage, and saying so is a lie."""
        for reason in coverage.SYNC_STOPPED_ERRORS:
            with self.subTest(reason=reason):
                c = conn(last_error=reason)
                self.assertEqual(coverage.sync_health(c)['health'], coverage.SYNC_STOPPED)
                self.assertNotEqual(coverage.state(c, now=NOW), coverage.RECONNECT)
                self.assertNotIn(reason, coverage.RECONNECT_ERRORS)

    def test_a_revoked_consent_is_blocked_and_does_ask(self):
        c = conn(last_error='reconnect_required')
        self.assertEqual(coverage.sync_health(c)['health'], coverage.SYNC_BLOCKED)
        self.assertEqual(coverage.state(c, now=NOW), coverage.RECONNECT)

    def test_an_insufficient_scope_is_blocked_even_with_no_error(self):
        h = coverage.sync_health(conn(), job(), permissions=caps(inventory=False))
        self.assertEqual(h['health'], coverage.SYNC_BLOCKED)

    def test_a_stopped_link_reads_as_delayed_on_the_badge(self):
        """Visible, and never a green tick -- the whole point of the fix."""
        self.assertEqual(coverage.state(conn(last_error=coverage.SYNC_FAILED), now=NOW),
                         coverage.DELAYED)

    def test_an_old_failure_does_not_override_a_newer_success(self):
        """A webhook can succeed without ever writing a job row."""
        stale = job(state='failed', error='worker_error', attempts=8,
                    at=NOW - dt.timedelta(hours=3))
        h = coverage.sync_health(conn(last_success_at=NOW - dt.timedelta(minutes=1)), stale)
        self.assertEqual(h['health'], coverage.SYNC_OK)
        self.assertEqual(h['attempts'], 0)

    def test_a_failure_after_the_last_success_is_believed(self):
        fresh = job(state='failed', error='worker_error', attempts=8, at=NOW)
        h = coverage.sync_health(conn(last_success_at=NOW - dt.timedelta(hours=3)), fresh)
        self.assertEqual(h['health'], coverage.SYNC_STOPPED)

    def test_a_link_that_has_never_succeeded_believes_the_job(self):
        fresh = job(state='failed', error='temporarily_unavailable', attempts=8, at=NOW)
        h = coverage.sync_health(conn(last_success_at=None), fresh)
        self.assertEqual(h['health'], coverage.SYNC_STOPPED)

    def test_a_record_level_failure_is_not_a_transport_failure(self):
        """"3 records failed" is a review queue, not a dead link."""
        h = coverage.sync_health(conn(), job(state='partial', error='records_failed'))
        self.assertNotEqual(h['health'], coverage.SYNC_STOPPED)

    def test_a_disconnected_link_asks_for_nothing(self):
        h = coverage.sync_health(conn(status='disconnected', last_error=coverage.SYNC_FAILED))
        self.assertEqual(h['health'], coverage.SYNC_OK)
        self.assertIsNone(h['reason'])

    def test_the_last_success_is_always_carried(self):
        moment = NOW - dt.timedelta(hours=2)
        for h in (coverage.sync_health(conn(last_success_at=moment)),
                  coverage.sync_health(conn(last_success_at=moment, last_error='sync_failed'))):
            self.assertEqual(h['last_success_at'], moment)

    def test_the_health_carries_no_credential(self):
        secretive = conn(config={'auto_sync': True, 'access_token': 'should-never-appear'})
        self.assertNotIn('should-never-appear', str(coverage.sync_health(secretive)))

    def test_a_dead_job_moves_the_badge_even_with_a_clean_column(self):
        """The production row at the moment the defect was found: job failed,
        column empty, and the screen a green tick for seven hours."""
        c = conn(last_error=None, last_success_at=NOW - dt.timedelta(hours=7))
        dead = job(state='failed', error='worker_error', attempts=8, at=NOW)
        self.assertEqual(coverage.state(c, job=dead, now=NOW), coverage.DELAYED)
        self.assertEqual(coverage.state(c, now=NOW), coverage.CONNECTED)

    def test_a_dead_job_older_than_the_last_success_does_not_move_it(self):
        c = conn(last_error=None, last_success_at=NOW - dt.timedelta(minutes=1))
        stale = job(state='failed', error='worker_error', attempts=8,
                    at=NOW - dt.timedelta(hours=3))
        self.assertEqual(coverage.state(c, job=stale, now=NOW), coverage.CONNECTED)
