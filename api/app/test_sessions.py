"""Reading a sign-in: the right key, fetched once, and no detail in the answer when it is refused."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from jwt.algorithms import ECAlgorithm

from app import auth


class Sessions(unittest.TestCase):
    def setUp(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        public = {**json.loads(ECAlgorithm.to_jwk(self.key.public_key())), "kid": "k1", "alg": "ES256", "use": "sig"}
        self.fetched, self.slow = 0, 0.0

        def fetch(client):
            self.fetched += 1
            time.sleep(self.slow)
            client.jwk_set_cache.put({"keys": [public]})
            client._last_successful_fetch = time.monotonic()
            return {"keys": [public]}
        auth._jwks_client.cache_clear()
        self.addCleanup(auth._jwks_client.cache_clear)
        for p in (mock.patch.object(jwt.PyJWKClient, "fetch_data", fetch),
                  mock.patch.object(auth, "settings", SimpleNamespace(supabase_url="https://x.example.org", supabase_jwt_secret=""))):
            p.start()
            self.addCleanup(p.stop)

    def token(self, kid="k1", key=None, alg="ES256", **more):
        claims = {"sub": "u1", "aud": "authenticated", "exp": int(time.time()) + 60, **more}
        return jwt.encode(claims, key or self.key, algorithm=alg, headers={"kid": kid})

    def refused(self, token):
        with self.assertRaises(HTTPException) as e:
            asyncio.run(auth.decode_token(token))
        self.assertEqual(e.exception.status_code, 401)
        self.assertEqual(set(e.exception.detail), {"en", "ar"})

    def test_a_good_session_is_read_and_the_keys_are_fetched_once(self):
        for _ in range(3):
            self.assertEqual(asyncio.run(auth.decode_token(self.token()))["sub"], "u1")
        self.assertEqual(self.fetched, 1)

    def test_bad_sessions_are_refused_without_saying_why(self):
        self.refused("nonsense")
        self.refused(self.token(exp=int(time.time()) - 5))
        self.refused(self.token(aud="other"))
        self.refused(self.token(key=ec.generate_private_key(ec.SECP256R1())))
        self.refused(self.token(key="x" * 40, alg="HS256"))

    def test_made_up_key_names_do_not_fetch_the_keys_again_and_again(self):
        for n in range(20):
            self.refused(self.token(kid=f"made-up-{n}"))
        self.assertLessEqual(self.fetched, 2)

    def test_others_are_served_while_the_keys_are_fetched(self):
        self.slow = 0.4

        async def both():
            reading = asyncio.create_task(auth.decode_token(self.token()))
            turns = 0
            while not reading.done():
                await asyncio.sleep(0.01)
                turns += 1
            return turns
        self.assertGreater(asyncio.run(both()), 5)


if __name__ == "__main__":
    unittest.main()
