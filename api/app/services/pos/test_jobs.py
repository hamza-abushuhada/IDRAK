import unittest
from unittest.mock import patch

from app.services.pos import jobs


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    def test_exponential_backoff_has_jitter_and_a_hard_cap(self):
        with patch.object(jobs.random, "uniform", side_effect=lambda low, high: (low, high)):
            self.assertEqual(jobs.retry_delay(1), (15, 30))
            self.assertEqual(jobs.retry_delay(2), (30, 60))
            self.assertEqual(jobs.retry_delay(1000), (900, 1800))

    async def test_invalid_scope_or_payload_does_not_claim_global_work(self):
        with self.assertRaises(ValueError):
            await jobs.run_one(connection_id="id")
        with self.assertRaises(ValueError):
            await jobs.run_one(org_id="org")
        with self.assertRaises(ValueError):
            await jobs.enqueue("org", "id", kind="catalog")
        with self.assertRaises(ValueError):
            await jobs.enqueue("org", "id", trigger="unknown")

    async def test_worker_only_persists_safe_error_codes(self):
        job = {"kind": "initial_import", "payload": {"trigger": "initial"},
               "connection": {"org_id": "org", "provider_code": "loyverse"}}
        for error, code in ((jobs.SourceAuthError, "reconnect_required"),
                            (jobs.SourceTemporaryError, "temporarily_unavailable"),
                            (TimeoutError, "worker_error")):
            with self.subTest(error=error), patch.object(jobs, "claim", return_value=job), \
                    patch.object(jobs.pipeline, "run_sync", side_effect=error("upstream details")) as sync, \
                    patch.object(jobs, "_finish") as finish:
                await jobs.run_one()
                finish.assert_awaited_once_with(job, {"status": "failed", "error": code})
                sync.assert_awaited_once_with("org", None, job["connection"], trigger="initial", initial=False)
